#!/usr/bin/env python3
"""Run Denmart's persistent, strict product-photo recovery from a Render shell.

The same engine is available in the admin dashboard at
/control/catalogue/photo-recovery. It aims for 500 additional verified photographs
but never fills the gap with a merely similar-looking product.

Usage:
    python scripts/import_verified_catalogue_photos.py --limit 500 --branch MAIN
"""
from __future__ import annotations
import argparse
from app import app
from models import Store
from services.catalogue_photo_recovery import run_to_completion


def main(limit: int, branch_code: str) -> None:
    with app.app_context():
        store = Store.query.filter_by(code=branch_code.upper(), is_active=True).first()
        if not store:
            raise SystemExit(f"Active branch {branch_code!r} was not found")
        state = run_to_completion(store.business_id, store.id, target=limit, batch_size=1)
        print("Photo recovery complete:")
        print(f"  verified photos cached: {state.get('cached', 0)} / {state.get('target', limit)}")
        print(f"  products checked:       {state.get('checked', 0)}")
        print(f"  safely skipped:         {state.get('skipped', 0)}")
        print(f"  source/validation errs: {state.get('errors', 0)}")
        if state.get("cached", 0) < limit:
            print("Fewer exact product matches were available. No unrelated images were assigned.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--branch", default="MAIN")
    args = parser.parse_args()
    main(max(1, min(args.limit, 500)), args.branch)
