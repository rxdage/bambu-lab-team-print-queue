from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile


def inspect_package(stream, filename):
    """Inspect the package directory only. Original bytes stay opaque to the web service."""
    if not filename.lower().endswith(".3mf"):
        raise ValueError("请选择 .3mf 工程或 .gcode.3mf 切片。")
    try:
        with ZipFile(stream) as archive:
            entries = archive.infolist()
            if len(entries) > 4096:
                raise ValueError("工程内文件过多。")
            names = [entry.filename for entry in entries]
            if len(set(names)) != len(names):
                raise ValueError("工程内存在重名文件，请重新导出。")
            for name in names:
                path = PurePosixPath(name)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in name
                    or ":" in name
                ):
                    raise ValueError("工程内文件路径无效。")
            slices = [n for n in names if n.lower().endswith(".gcode")]
            if len(slices) > 1:
                raise ValueError("请从 Studio 单独导出要打印的一盘。")
            if slices and archive.getinfo(slices[0]).file_size > 0:
                return True
            if filename.lower().endswith(".gcode.3mf") or not any(
                n.lower().endswith(".model") and archive.getinfo(n).file_size
                for n in names
            ):
                raise ValueError("找不到可识别的模型或单盘刀路。")
            return False
    except BadZipFile:
        raise ValueError("文件不是有效的 3MF 压缩包。") from None
    finally:
        stream.seek(0)
