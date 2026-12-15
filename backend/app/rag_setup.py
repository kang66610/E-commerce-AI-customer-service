"""Download the pinned ONNX BGE models used by hybrid knowledge retrieval."""

from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

import click
from flask import current_app
from flask.cli import with_appcontext

REPOS = {
    "embedding": {
        "base": "https://huggingface.co/Xenova/bge-m3/resolve/main",
        "files": {
            "onnx/model_quantized.onnx": ("model_quantized.onnx", 569_694_530),
            "tokenizer.json": ("tokenizer.json", 17_082_821),
        },
        "config": "RAG_EMBEDDING_MODEL_DIR",
    },
    "reranker": {
        "base": "https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/main",
        "files": {
            "onnx/model_quantized.onnx": ("model_quantized.onnx", 570_727_094),
            "tokenizer.json": ("tokenizer.json", 17_082_900),
        },
        "config": "RAG_RERANKER_MODEL_DIR",
    },
}


def fetch(directory, base, relative, name, size):
    output = directory / name
    if output.is_file() and output.stat().st_size == size:
        return output, False
    temporary = None
    try:
        with urlopen(f"{base}/{relative}", timeout=60) as source, NamedTemporaryFile(
            dir=directory, prefix="download-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            checksum = sha256()
            total = 0
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > size:
                    raise ValueError("下载内容超过预期大小")
                checksum.update(chunk)
                stream.write(chunk)
        if total != size:
            raise ValueError(f"文件大小不符：{total} != {size}")
        temporary.replace(output)
        return output, checksum.hexdigest()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@click.command("setup-rag")
@click.option("--only", type=click.Choice(["embedding", "reranker"]), default=None,
              help="只准备其中一个模型。")
@with_appcontext
def setup_rag(only):
    """Prepare BGE-M3 and BGE reranker ONNX files for hybrid retrieval."""
    for key, repo in REPOS.items():
        if only and key != only:
            continue
        directory = Path(current_app.config[repo["config"]])
        directory.mkdir(parents=True, exist_ok=True)
        for relative, (name, size) in repo["files"].items():
            try:
                output, digest = fetch(directory, repo["base"], relative, name, size)
            except (OSError, ValueError) as error:
                raise click.ClickException(f"准备 {name} 失败：{error}") from error
            click.echo(f"Verified {output.name} ({output.stat().st_size} bytes)"
                       + (f" sha256={digest}" if digest else ""))
