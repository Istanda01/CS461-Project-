"""Input validation and bounded image decoding shared by web UI and tests."""
from contextlib import contextmanager
import io
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000


@contextmanager
def _validated_image(data):
    """Open and validate JPG/PNG bytes within size and pixel bounds."""
    if not data or len(data) > MAX_BYTES:
        raise ValueError("ไฟล์ว่างหรือมีขนาดเกิน 10 MB")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {"JPEG", "PNG"}:
                raise ValueError("รองรับเฉพาะไฟล์ JPG และ PNG")
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("ภาพมีความละเอียดเกิน 20 ล้านพิกเซล กรุณาลดขนาดภาพ")
            source.load()
            yield source
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("อ่านไฟล์ภาพไม่สำเร็จ กรุณาใช้ JPG หรือ PNG ที่สมบูรณ์") from exc


def decode_image(data):
    """Validate and decode image bytes to an upright RGB PIL image."""
    with _validated_image(data) as source:
        return ImageOps.exif_transpose(source).convert("RGB")


def prepare_inference_input(data):
    """Validate bytes and keep raw bytes for TensorFlow decoding unless EXIF rotation is needed."""
    with _validated_image(data) as source:
        orientation = source.getexif().get(274, 1)
        if orientation not in (None, 1):
            return ImageOps.exif_transpose(source).convert("RGB")
        return data
