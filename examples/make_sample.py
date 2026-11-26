"""Create a generic 12 mm cube project using the 3MF Core format."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

VERTICES = [
    (0, 0, 0),
    (12, 0, 0),
    (12, 12, 0),
    (0, 12, 0),
    (0, 0, 12),
    (12, 0, 12),
    (12, 12, 12),
    (0, 12, 12),
]
FACES = [
    (0, 2, 1),
    (0, 3, 2),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (1, 2, 6),
    (1, 6, 5),
    (2, 3, 7),
    (2, 7, 6),
    (3, 0, 4),
    (3, 4, 7),
]


def make_sample(destination):
    vertices = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in VERTICES)
    triangles = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in FACES)
    model = f"""<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
    <resources><object id="1" type="model" name="Cube"><mesh><vertices>{vertices}</vertices>
    <triangles>{triangles}</triangles></mesh></object></resources><build><item objectid="1"/></build></model>"""
    with ZipFile(destination, "x", compression=ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
        <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
        <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>""",
        )
        archive.writestr(
            "_rels/.rels",
            """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
        <Relationship Id="model" Target="/3D/3dmodel.model" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>""",
        )
        archive.writestr("3D/3dmodel.model", model)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    make_sample(parser.parse_args().output)
