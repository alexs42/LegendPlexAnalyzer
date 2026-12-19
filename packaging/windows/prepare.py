"""Assemble the files to copy into the rig's tests directory, without any application code."""
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from importlib.util import find_spec

HERE = Path(__file__).resolve().parent
WRITERS = {"python_docx", "python_pptx", "reportlab", "xlsxwriter", "charset_normalizer", "lxml"}


def prepare(source, output, wheels):
    tests = source / "tests"
    output.mkdir(exist_ok=True, parents=True)
    for path in [HERE / f for f in ("run_all.py", "start_walk.py", "assistant_walk.py", "document_walk.py")] + [
            HERE.parent / "test_launcher.py", tests / "web/interface_walk.py", tests / "web/assistant_ui.py",
            tests / "web/design_walk.py", tests / "web/design_files.py"]:
        shutil.copyfile(path, output / path.name)
    with ZipFile(output / "units.zip", "w", compression=ZIP_DEFLATED) as archive:
        # All non-browser tests, including static checks against the bundled web tree.
        for path in [*sorted(tests.glob("*.py")), tests / "web/test_web_static.py"]:
            archive.write(path, "cases/" + path.relative_to(tests).as_posix())
        # Only test document writers and their dependencies. Never stage application readers.
        for name in sorted(WRITERS):
            wheel, = wheels.glob(name + "-*.whl")
            if not wheel.name.endswith(("-cp312-cp312-win_amd64.whl", "-none-any.whl")):
                raise ValueError(f"Expected a Windows x64 or universal wheel for {name}")
            with ZipFile(wheel) as whl:
                for f in whl.namelist():
                    if not f.endswith("/"):
                        archive.writestr("lib/" + f, whl.read(f))
        # These are pure Python packages for the isolated test path, never installed into the product.
        shim = find_spec("py")
        if shim and Path(shim.origin).name == "py.py":
            archive.write(shim.origin, "lib/py.py")
        for name in ("pytest", "_pytest", "pluggy", "iniconfig", "pygments", "packaging", "colorama"):
            spec = find_spec(name)
            folder = Path(spec.origin).parent if spec else Path("/usr/lib/python3/dist-packages") / name
            if not (folder / "__init__.py").is_file():
                raise RuntimeError("Install the test dependency " + name)
            for file in sorted(folder.rglob("*.py")):
                archive.write(file, "lib/" + file.relative_to(folder.parent).as_posix())


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
