"""Build a source-only release. New files must be opted in here."""

import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    ".": ".env.example .gitignore README.md TECHNOLOGY.md pyproject.toml uv.lock Clarity.command",
    "benchmarks": "results.json",
    "docs/demo": "README.md player.jpg",
    "clarity": """
        __init__.py __main__.py adaptive.py anthropic.py audit.py benchmark.py captions.py catalog.py common.py controls.py editor.py
        eleven.py interaction.py listening.py media.py mix.py models.py pace.py phrases.py pipeline.py
        pronunciation.py prosody.py qualifications.py retell.py scenes.py style.py
        terminology.py verify.py visual.py web.py windows.py workload.py
    """,
    "scripts": "Info.plist build-app icon.swift launcher.swift package.py run-server slides.swift",
    "ui": """
        app.css app.js brand.svg common.js costs.js developers.html developers.js developers.css icons.js index.html player.js ranges.js
        sliders.js styles.js timing.js transcript.js
    """,
    "tests": """
        conftest.py test_adaptive.py test_anthropic.py test_configuration.py test_audio_pipeline.py test_benchmark.py test_catalog.py test_boundaries.py test_controls.py test_convention.py
        test_prosody.py test_scenes.py test_services.py test_terminology.py test_timing.mjs test_costs.mjs test_workload.py
    """,
}


def main():
    paths = [Path(folder) / name for folder, files in SOURCES.items() for name in files.split()]
    for path in paths:
        source = ROOT / path
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"Missing or linked source file: {path}")
    if (ROOT / ".env.example").read_text().splitlines() != [
        "OPENAI_API_KEY=",
        "ANTHROPIC_API_KEY=",
        "ELEVENLABS_API_KEY=",
    ]:
        raise ValueError("The key template must be empty.")
    # Never package a private report or an unrecognized field, even under the public name.
    sys.path.insert(0, str(ROOT))
    from clarity import catalog

    catalog.load(catalog.SHARED, catalog.Archive)
    output = ROOT / "dist" / "clarity.zip"
    output.parent.mkdir(exist_ok=True)
    tmp = output.with_suffix(".tmp")
    with ZipFile(tmp, "w", compression=ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(ROOT / path, Path("clarity") / path)
    tmp.replace(output)
    print(f"Packaged {len(paths)} source files in {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
