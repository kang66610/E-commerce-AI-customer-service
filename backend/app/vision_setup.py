from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

import click
from flask import current_app
from flask.cli import with_appcontext


REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"
MODEL_URL = f"https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/{REVISION}"
ASSETS = {
    "onnx/text_model_quantized.onnx": (64504507, "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a"),
    "onnx/vision_model_quantized.onnx": (89117001, "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"),
    "tokenizer.json": (2224119, "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd"),
    "preprocessor_config.json": (520, "6f638fb9401a6d6296feff533ee7efe657b787c49f954f82f5906b36ef2a1b1f"),
}


def valid_asset(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest() == digest


def fetch_asset(directory, relative, size, digest):
    output = directory / Path(relative).name
    if valid_asset(output, size, digest):
        return output.name
    temporary = None
    try:
        with urlopen(f"{MODEL_URL}/{relative}", timeout=30) as source, NamedTemporaryFile(
            dir=directory, prefix="download-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            checksum = sha256()
            total = 0
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > size:
                    raise ValueError("Unexpected model file size")
                checksum.update(chunk)
                stream.write(chunk)
        if total != size or checksum.hexdigest() != digest:
            raise ValueError("Model file integrity check failed")
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return output.name


@click.command("setup-vision")
@with_appcontext
def setup_vision():
    """Prepare the pinned local image recognition files."""
    directory = Path(current_app.config["VISION_MODEL_DIR"])
    directory.mkdir(parents=True, exist_ok=True)
    for relative, (size, digest) in ASSETS.items():
        try:
            name = fetch_asset(directory, relative, size, digest)
        except (OSError, ValueError) as error:
            raise click.ClickException(f"Could not prepare {Path(relative).name}: {error}") from error
        click.echo(f"Verified {name}")
