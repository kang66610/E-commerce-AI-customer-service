from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_IMAGE_BYTES = 5 * 1024 * 1024
FORMATS = ("JPEG", "PNG", "WEBP")


class InvalidImage(ValueError):
    pass


def normalize_image(data):
    if not data:
        raise InvalidImage("请选择一张图片。")
    try:
        with Image.open(BytesIO(data), formats=list(FORMATS)) as source:
            if min(source.size) < 32 or source.width * source.height > 20_000_000:
                raise InvalidImage("图片的宽和高应至少为 32 像素，总像素不能超过 2000 万。")
            if getattr(source, "is_animated", False):
                raise InvalidImage("请选择静态 JPG、PNG 或 WebP 图片。")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((1024, 1024))
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
            output = BytesIO()
            image.convert("RGB").save(output, format="JPEG", quality=85, optimize=True)
            return output.getvalue(), *image.size
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise InvalidImage("无法读取这张图片。请选择有效的 JPG、PNG 或 WebP 文件。") from error
