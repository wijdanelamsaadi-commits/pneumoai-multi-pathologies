from io import BytesIO
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import main


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_valid_upload_reaches_inference(self):
        image = BytesIO()
        with Image.new("L", (2, 2), color=120) as source:
            source.save(image, format="PNG")
        with patch.object(main, "predict_binary", return_value={"prediction": "Normal", "confidence": 90}) as predict:
            result = self.client.post("/analyze", files={"image": ("sample.png", image.getvalue(), "image/png")})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"prediction": "Normal", "confidence": 90})
        predict.assert_called_once()

    def test_oversized_and_unreadable_uploads_are_rejected(self):
        with patch.object(main, "MAX_IMAGE_BYTES", 3):
            result = self.client.post("/analyze", files={"image": ("sample.png", b"abcd", "image/png")})
        self.assertEqual(result.status_code, 413)
        result = self.client.post("/analyze", files={"image": ("sample.png", b"bad image", "image/png")})
        self.assertEqual(result.status_code, 400)
