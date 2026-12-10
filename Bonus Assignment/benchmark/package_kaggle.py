"""Stage a private Kaggle retrieval or knowledge-tracing benchmark."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
source = ROOT / "benchmark"
target = ROOT / ".runtime" / "kaggle-pilot"


def main():
    manifest = json.loads((source / "kernel-metadata.json").read_text(encoding="utf-8"))
    manifest["id"] = manifest["id"].split("/")[0] + "/universal-tutor-course-pilot"
    manifest["title"] = "Universal Tutor Course Pilot"
    data = json.loads((source / "results" / "pilot-retrieval.json").read_text(encoding="utf-8"))
    engine = (source / "evaluate.py").read_text(encoding="utf-8")
    engine = engine.rsplit('if __name__ == "__main__":', 1)[0]
    tail = """
if __name__ == "__main__":
    Path("/kaggle/working/pilot-input.json").write_text(json.dumps(PILOT_DATA, ensure_ascii=False), encoding="utf-8")
    os.environ["BENCHMARK_DATA"] = "/kaggle/working/pilot-input.json"
    main()
"""
    target.mkdir(parents=True, exist_ok=True)
    (target / "kernel-metadata.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (target / manifest["code_file"]).write_text(
        engine + "PILOT_DATA = " + repr(data) + "\n" + tail, encoding="utf-8",
    )
    print(manifest["id"])


def package_kt():
    from tutor import practice

    folder = ROOT / ".runtime" / "kaggle-kt"
    manifest = json.loads((source / "kernel-metadata.json").read_text(encoding="utf-8"))
    manifest.update(id=manifest["id"].split("/")[0] + "/universal-tutor-kt-calibration",
                    title="Universal Tutor KT Calibration", code_file="kt-calibrate.py")
    shared = (source / "kt_check.py").read_text(encoding="utf-8").split("\ndef replay(", 1)[0]
    shared = "\n".join(line for line in shared.splitlines() if not line.startswith("from tutor.practice import "))
    constants = "\n".join(f"{name} = {getattr(practice, name)!r}"
                          for name in ("BKT_INITIAL", "BKT_LEARN", "BKT_GUESS", "BKT_SLIP"))
    engine = (source / "kt_calibrate.py").read_text(encoding="utf-8")
    engine = "\n".join(line for line in engine.splitlines() if not line.startswith("from benchmark.kt_check import "))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kernel-metadata.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (folder / manifest["code_file"]).write_text(shared + "\n\n" + constants + "\n\n" + engine + "\n", encoding="utf-8")
    print(manifest["id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kt", action="store_true", help="Stage the CUDA knowledge-tracing calibration.")
    if parser.parse_args().kt:
        package_kt()
    else:
        main()
