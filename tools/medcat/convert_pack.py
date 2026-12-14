"""Convert a MedCAT v1 model pack to v2 once, so it no longer converts on every start.

Runs inside the MedCAT image (see MEDCAT.md):

    docker compose -f tools/medcat/docker-compose.yml run --rm medcat \
        python -u /tools/convert_pack.py /cat/models/<v1 pack> <new name>

Writes /cat/models/<new name> (folder and .zip); the original is not changed.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

CHECK_TEXT = "The patient has type 2 diabetes mellitus and hypertension and was treated with metformin."


def _stamp(label: str, started: float) -> None:
    print(f"{label}: {time.perf_counter() - started:.0f}s", flush=True)


def _load_bare_folder(source: Path):
    """Convert a v1 folder that has only cdb.dat and vocab.dat (e.g. the MedMentions demo pack).

    A full pack also has config.json and its own spaCy tokenizer folder. Without them, MedCAT's
    converter tries to download the scispaCy tokenizer, which fails. So build the model here
    with en_core_web_md, the tokenizer already in the MedCAT image (MedCAT uses it in place of
    scispaCy anyway)."""
    from medcat.cat import CAT
    from medcat.utils.legacy.convert_cdb import get_cdb_from_old
    from medcat.utils.legacy.convert_meta_cat import get_meta_cat_from_old
    from medcat.utils.legacy.convert_vocab import get_vocab_from_old
    from medcat.utils.legacy.helpers import fix_subnames

    cdb = get_cdb_from_old(str(source / "cdb.dat"), fix_spacy_model_name=True)
    cat = CAT(cdb, get_vocab_from_old(str(source / "vocab.dat")), cdb.config)
    fix_subnames(cat)
    # MetaCAT models (e.g. Status) are subfolders with config.json and model.dat.
    for folder in sorted(p for p in source.iterdir() if (p / "model.dat").exists() and (p / "config.json").exists()):
        print(f"Adding MetaCAT model {folder.name}", flush=True)
        cat.add_addon(get_meta_cat_from_old(str(folder), cat.pipe.tokenizer))
    return cat


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="v1 model pack inside the container, e.g. /cat/models/umls_sm.zip")
    parser.add_argument("name", help="name of the converted pack, e.g. umls_sm_v2")
    parser.add_argument("--target", default="/cat/models", help="folder to write to (default /cat/models)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from medcat.cat import CAT
    from medcat.utils.legacy.identifier import is_legacy_model_pack

    source = Path(args.source)
    if not source.exists():
        print(f"Not found inside the container: {source}. Is it in MEDCAT_MODELS_DIR?", file=sys.stderr)
        return 1
    target = Path(args.target) / args.name
    if target.exists():
        print(f"{target} already exists; choose another name or delete it first.", file=sys.stderr)
        return 1
    if source.is_dir() and not is_legacy_model_pack(str(source)):
        print(f"{source} is already a MedCAT v2 pack; nothing to convert.")
        return 0

    started = time.perf_counter()
    print("Loading and converting the v1 pack (can take up to an hour)...", flush=True)
    if source.is_dir() and (source / "cdb.dat").exists() and not (source / "config.json").exists():
        cat = _load_bare_folder(source)
    else:
        cat = CAT.load_model_pack(str(source))
    _stamp("Loaded and converted", started)

    entities = cat.get_entities(CHECK_TEXT)["entities"]
    if not entities:
        print("Warning: the converted model found no entities in the check sentence.", flush=True)
    for entity in entities.values():
        print(f"  {entity.get('source_value')!r} -> {entity.get('cui')} {entity.get('type_ids')}", flush=True)

    started = time.perf_counter()
    saved = cat.save_model_pack(args.target, pack_name=args.name, add_hash_to_pack_name=False)
    _stamp(f"Saved {saved}", started)
    print(f"Done. Set MEDCAT_MODEL_PACK={args.name} in tools/medcat/.env", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
