#!/usr/bin/env python3
"""Export Denmart's catalogue and current image choices into a GitHub-ready vault.

Prices, stock, customers, users, orders, payments and history are deliberately
excluded. Image bytes already saved in the DB and product photos already in the
project's static tree are copied into a content-addressed local asset vault.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
import mimetypes
import re
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

TABLES = ("categories", "products", "product_images", "product_aliases")
IMAGE_EXT = {
    "image/webp": ".webp", "image/jpeg": ".jpg", "image/png": ".png",
    "image/gif": ".gif", "image/avif": ".avif"
}


def dump_rows(conn: sqlite3.Connection, table: str):
    cur = conn.execute(f'PRAGMA table_info("{table}")')
    columns = [r[1] for r in cur.fetchall()]
    rows = [dict(zip(columns, row)) for row in conn.execute(f'SELECT * FROM "{table}"').fetchall()]
    return columns, rows


def safe_static_file(project_root: Path, ref: str):
    if not ref.startswith("/static/") or ".." in ref.split("?", 1)[0].split("/"):
        return None
    rel = unquote(ref.split("?", 1)[0]).removeprefix("/static/")
    static_root = (project_root / "static").resolve()
    candidate = (static_root / rel).resolve()
    try:
        candidate.relative_to(static_root)
    except ValueError:
        return None
    if candidate.is_file() and candidate.stat().st_size:
        return candidate
    return None


def get_image_bytes(ref: str, project_root: Path):
    raw = str(ref or "").strip()
    if raw.startswith("data:image/"):
        m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.*)$", raw, flags=re.S)
        if not m:
            return None
        mime = m.group(1).lower()
        try:
            payload = base64.b64decode(m.group(2), validate=False)
        except Exception:
            return None
        ext = IMAGE_EXT.get(mime) or mimetypes.guess_extension(mime) or ".img"
        return (payload, ext, "data_uri") if payload else None
    fp = safe_static_file(project_root, raw)
    if fp:
        ext = fp.suffix.lower() or ".img"
        return (fp.read_bytes(), ext, "static_file")
    return None


def image_row_priority(row):
    source = str(row.get("source_type") or "").upper()
    if source.startswith("ADMIN_"):
        return 0
    if source == "GITHUB_CATALOGUE":
        return 1
    if source == "DENMART-OFFLINE-CACHE" or source == "DENMART_OFFLINE_CACHE":
        return 2
    return 3


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", required=True, help="SQLite backup created by Denmart")
    ap.add_argument("--project-root", required=True, help="Denmart source project root (for /static photo paths)")
    ap.add_argument("--output-root", required=True, help="A staging folder for GitHub-ready files")
    args = ap.parse_args()

    db_path = Path(args.db).expanduser().resolve()
    project_root = Path(args.project_root).expanduser().resolve()
    out = Path(args.output_root).expanduser().resolve()
    if not db_path.is_file():
        raise SystemExit(f"SQLite backup not found: {db_path}")
    if not (project_root / "static").is_dir():
        raise SystemExit(f"Project static folder not found: {project_root / 'static'}")
    out.mkdir(parents=True, exist_ok=True)
    obsolete_vault = out / "static" / "catalogue" / "github-vault"
    if obsolete_vault.exists():
        shutil.rmtree(obsolete_vault)
    barcode_images = out / "static" / "catalogue" / "by-barcode"
    barcode_images.mkdir(parents=True, exist_ok=True)
    seed_dir = out / "seed"
    seed_dir.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise SystemExit(f"SQLite integrity check failed: {integrity}")

    data = {}
    for table in TABLES:
        data[table] = dump_rows(conn, table)
    products = {str(r["id"]): r for r in data["products"][1]}
    pi_by_product = {}
    for row in data["product_images"][1]:
        pi_by_product.setdefault(str(row.get("product_id") or ""), []).append(row)

    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest_items = {}
    asset_bytes = {}
    product_image_rows = []
    mapped = 0
    external_fallbacks = []
    product_rows = []
    seen_image_hashes = {}
    duplicate_images_skipped = []

    for pid, product in products.items():
        rows = sorted(pi_by_product.get(pid, []), key=lambda x: (
            image_row_priority(x),
            0 if int(x.get("is_primary") or 0) else 1,
            str(x.get("created_at") or "")
        ))
        candidates = []
        # Admin-edited image row wins: this protects the presentable replacement
        # from a stale remote/source-cache image for the same product.
        candidates.extend((r.get("image_url"), r) for r in rows if str(r.get("source_type") or "").upper().startswith("ADMIN_"))
        # Direct product image is the current storefront primary; then local cache
        # rows are considered before any older external reference.
        candidates.append((product.get("image_url"), None))
        candidates.extend((r.get("image_url"), r) for r in rows if str(r.get("source_type") or "").lower() == "denmart-offline-cache")
        candidates.extend((r.get("image_url"), r) for r in rows)

        chosen = None
        for ref, row in candidates:
            payload = get_image_bytes(str(ref or ""), project_root)
            if payload:
                chosen = (ref, row, payload)
                break

        p_copy = dict(product)
        if chosen:
            original_ref, chosen_row, (blob, ext, kind) = chosen
            sha = hashlib.sha256(blob).hexdigest()
            prior_owner = seen_image_hashes.get(sha)
            if prior_owner and prior_owner != pid:
                duplicate_images_skipped.append({"product_id": pid, "duplicate_of": prior_owner,
                                                 "product_name": product.get("name"), "sha256": sha})
                # Retain the source DB rows in the seed rather than creating a
                # second byte-identical file under another barcode.
                product_image_rows.extend(rows)
                product_rows.append(p_copy)
                continue
            seen_image_hashes[sha] = pid
            barcode = str(product.get("barcode") or "").strip()
            safe_barcode = barcode if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", barcode) else ""
            safe_pid = re.sub(r"[^A-Za-z0-9_-]", "-", pid)[:60]
            filename = (safe_barcode or f"PENDING-BARCODE-EXPORT-{safe_pid}") + ext
            dest = barcode_images / filename
            dest.write_bytes(blob)
            asset_path = "/static/catalogue/by-barcode/" + filename
            p_copy["image_url"] = asset_path
            source_type = str((chosen_row or {}).get("source_type") or ("PRODUCT_FIELD" if kind == "data_uri" else "PROJECT_STATIC"))
            created_at = str((chosen_row or {}).get("created_at") or product.get("updated_at") or "")
            manifest_items[pid] = {
                "product_name": product.get("name"),
                "product_slug": product.get("slug"),
                "brand": product.get("brand"),
                "image_url": asset_path,
                "asset_file": "static/catalogue/by-barcode/" + filename,
                "sha256": sha,
                "bytes": len(blob),
                "source_type": source_type,
                "source_kind": kind,
                "source_license": (chosen_row or {}).get("license_info"),
                "source_created_at": created_at,
            }
            # A single GitHub-owned primary image row is exported per mapped SKU.
            original_id = (chosen_row or {}).get("id")
            stable_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"denmart-github-media:{pid}:{sha}"))
            product_image_rows.append({
                "id": stable_id,
                "product_id": pid,
                "image_url": asset_path,
                "thumbnail_url": asset_path,
                "alt_text": str(product.get("name") or "Denmart product")[:240],
                "source_type": "GITHUB_CATALOGUE",
                "license_info": f"GitHub media vault export; original source type: {source_type}; original licence metadata preserved in seed manifest.",
                "sort_order": 0,
                "is_primary": 1,
                "created_at": generated_at.replace("T", " ").replace("+00:00", ""),
            })
            mapped += 1
        else:
            # Keep an existing external URL as a temporary fallback when no local
            # image bytes exist. It is explicitly listed in the manifest as external.
            ref = str(product.get("image_url") or "").strip()
            if ref.startswith(("http://", "https://")):
                external_fallbacks.append({"product_id": pid, "name": product.get("name"), "brand": product.get("brand"), "url": ref})
            product_image_rows.extend(rows)
        product_rows.append(p_copy)

    # Rewrite the seed's image table so replaced SKUs have only their chosen final
    # photo. Products without a bundled photo keep their pre-existing references.
    manifest = {
        "format": "denmart-github-media-v1",
        "generated_at": generated_at,
        "image_count": mapped,
        "unique_asset_count": len(seen_image_hashes),
        "duplicate_images_skipped": duplicate_images_skipped,
        "external_fallback_count": len(external_fallbacks),
        "images": manifest_items,
        "external_fallbacks": external_fallbacks,
        "policy": "GitHub media paths are canonical for listed product IDs. Newer ADMIN_UPLOAD/ADMIN_GALLERY changes in the live database are preserved until they are exported into a newer manifest.",
    }
    (seed_dir / "catalogue_image_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    blocks = {}
    for table in TABLES:
        cols, rows = data[table]
        if table == "products":
            rows = product_rows
        elif table == "product_images":
            rows = product_image_rows
        blocks[table] = {"columns": cols, "rows": rows}
    # Important: store_products is omitted. Selling price, cost, stock and
    # availability continue to come from Denmart's restorable live database.
    seed = {
        "format": "denmart-github-catalogue-v2",
        "generated_at": generated_at,
        "source_database": db_path.name,
        "table_counts": {name: len(block["rows"]) for name, block in blocks.items()},
        "tables": blocks,
        "note": "No prices, costs, stock quantities, users, customers, sales, orders, payments or operational history are in this GitHub catalogue seed.",
    }
    (seed_dir / "catalogue_seed.json").write_text(json.dumps(seed, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    conn.close()

    total_bytes = sum(p.stat().st_size for p in barcode_images.glob("*"))
    print(json.dumps({
        "exported_products": len(products),
        "canonical_product_images": mapped,
        "unique_image_assets": len(list(barcode_images.glob("*"))),
        "barcode_image_bytes": total_bytes,
        "external_fallbacks_not_bundled": len(external_fallbacks),
        "seed_tables": seed["table_counts"],
        "output_root": str(out),
    }, indent=2))

if __name__ == "__main__":
    main()
