import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock

os.environ["TF_CPP_MIN_LOG_LEVEL"] = "2"

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
import numpy as np
from PIL import Image
from starlette.concurrency import run_in_threadpool


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BINARY_MODEL_PATH = PROJECT_ROOT / "models" / "pneumonia_binary.keras"
LEGACY_BINARY_MODEL_PATH = PROJECT_ROOT / "models" / "pneumonia_model.keras"
IMAGE_SIZE = 224
PNEUMONIA_THRESHOLD = 0.5
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
INFERENCE_LOCK = Lock()


app = FastAPI(
    title="PneumoAI API",
    description="API binaire pour la detection Pneumonia / Normal sur radiographies thoraciques.",
    version="2.1.0",
)

def get_allowed_origins() -> list[str]:
    origins = os.getenv(
        "FRONTEND_ORIGINS",
        "https://pneumoai-pneumonia-detection.vercel.app",
    )
    return [origin.strip() for origin in origins.split(",") if origin.strip()]


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "PneumoAI FastAPI backend",
        "docs": "/docs",
        "health": "/health",
    }


def resolve_model_path() -> Path:
    if BINARY_MODEL_PATH.exists():
        return BINARY_MODEL_PATH
    if LEGACY_BINARY_MODEL_PATH.exists():
        return LEGACY_BINARY_MODEL_PATH
    raise FileNotFoundError(
        "Aucun modele binaire Pneumonia/Normal trouve. "
        f"Attendu: {BINARY_MODEL_PATH} ou {LEGACY_BINARY_MODEL_PATH}."
    )


@lru_cache(maxsize=1)
def get_model():
    from tensorflow.keras.models import load_model

    return load_model(str(resolve_model_path()))


def preprocess_for_binary_model(image: Image.Image) -> np.ndarray:
    img_resized = image.resize((IMAGE_SIZE, IMAGE_SIZE))
    img_array = np.asarray(img_resized, dtype=np.float32) / 255.0
    return np.expand_dims(img_array, axis=0)


def predict_binary(image: Image.Image) -> dict:
    raw_prediction = get_model().predict(preprocess_for_binary_model(image), verbose=0)
    pneumonia_probability = float(np.ravel(raw_prediction)[0])
    normal_probability = 1.0 - pneumonia_probability

    if pneumonia_probability >= PNEUMONIA_THRESHOLD:
        prediction = "Pneumonia"
        confidence = pneumonia_probability
    else:
        prediction = "Normal"
        confidence = normal_probability

    return {
        "prediction": prediction,
        "confidence": int(round(confidence * 100)),
    }


@app.get("/health")
def health_check() -> dict[str, str]:
    try:
        model_path = resolve_model_path()
        model_status = "ready"
    except FileNotFoundError:
        model_path = BINARY_MODEL_PATH
        model_status = "missing"

    return {
        "status": "ok",
        "version": "2.1.0",
        "task": "binary_pneumonia_detection",
        "classes": "Normal,Pneumonia",
        "model": str(model_path),
        "model_status": model_status,
    }


def analyze_image_bytes(image_bytes: bytes) -> dict:
    try:
        with Image.open(BytesIO(image_bytes)) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=413, detail="L'image dépasse 20 mégapixels.")
            pil_image = source.convert("RGB")
    except Image.DecompressionBombError as exc:
        raise HTTPException(status_code=413, detail="L'image dépasse 20 mégapixels.") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Image invalide ou illisible.") from exc

    with pil_image, INFERENCE_LOCK:
        try:
            return predict_binary(pil_image)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail="Le modèle binaire est indisponible.") from exc


@app.post("/analyze")
async def analyze_image(image: UploadFile = File(...)) -> dict:
    try:
        if not image.content_type or not image.content_type.startswith("image/"):
            raise HTTPException(status_code=400, detail="Le fichier envoye doit etre une image.")
        image_bytes = await image.read(MAX_IMAGE_BYTES + 1)
    finally:
        await image.close()

    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Le fichier dépasse 8 Mio.")
    return await run_in_threadpool(analyze_image_bytes, image_bytes)
