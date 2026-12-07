import os
import re
import json
import asyncio
from datetime import datetime, timezone, timedelta
from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
SESSION_STR = os.environ["TG_SESSION"]
TARGET_BOT = os.environ["TARGET_BOT"]
DB_FILE = "data_fp.json"

WIB = timezone(timedelta(hours=7))
BULAN_PENDEK = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "Mei", 6: "Jun",
    7: "Jul", 8: "Agu", 9: "Sep", 10: "Okt", 11: "Nov", 12: "Des"
}

def load_db():
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data.get("items"), list):
                    return data
        except Exception:
            pass
    return {
        "app": "fingerprint-manager",
        "version": 2,
        "last_msg_id": 0,
        "last_sync_added": 0,
        "last_sync_dup": 0,
        "savedAt": "",
        "customFolders": [],
        "items": []
    }

def validasi_baris_fp(raw_line):
    line = str(raw_line or "").strip()
    if not line or "|" not in line or len(line) < 50:
        return None
    if not re.search(r"[A-Za-z0-9+/]{20,}={0,2}", line):
        return None
    parts = line.split("|")
    if len(parts) < 5:
        return None
    return line

def ekstrak_trx(teks, nama_file=""):
    for sumber in (teks, nama_file):
        cocok = re.search(r"(TRX-[A-Z0-9]+)", sumber or "")
        if cocok:
            return cocok.group(1)
    return ""

async def main():
    db = load_db()
    existing_fps = {item["fp"] for item in db["items"] if isinstance(item, dict) and "fp" in item}
    min_id = int(db.get("last_msg_id", 0))
    max_msg_id = min_id
    added_count = 0
    dup_count = 0

    async with TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH) as client:
        async for msg in client.iter_messages(TARGET_BOT, min_id=min_id, reverse=True):
            if msg.id > max_msg_id:
                max_msg_id = msg.id

            if msg.out:
                continue

            teks = msg.raw_text or ""
            nama_file = msg.file.name if (msg.file and msg.file.name) else ""

            is_fp_text = "Fingerprint spesial!" in teks
            is_fp_file = nama_file.startswith("fingerprint-spesial-") and nama_file.endswith(".txt")

            if not (is_fp_text or is_fp_file):
                continue

            waktu_wib = msg.date.astimezone(WIB)
            folder_bulan = waktu_wib.strftime("%Y-%m")
            date_label = f"{waktu_wib.day:02d} {BULAN_PENDEK[waktu_wib.month]} {waktu_wib.year}"
            trx_id = ekstrak_trx(teks, nama_file)

            baris_mentah = []
            if is_fp_file:
                file_bytes = await msg.download_media(bytes)
                if file_bytes:
                    baris_mentah.extend(file_bytes.decode("utf-8", errors="ignore").splitlines())
            elif is_fp_text:
                baris_mentah.extend(teks.splitlines())

            for idx, baris in enumerate(baris_mentah):
                fp_valid = validasi_baris_fp(baris)
                if not fp_valid:
                    continue
                if fp_valid in existing_fps:
                    dup_count += 1
                    continue

                existing_fps.add(fp_valid)
                db["items"].append({
                    "id": f"fp_{msg.id}_{idx}",
                    "fp": fp_valid,
                    "folder": folder_bulan,
                    "label": "fingerprint-spesial",
                    "trx": trx_id,
                    "note": "",
                    "copied": False,
                    "copiedAt": None,
                    "dateLabel": date_label
                })
                added_count += 1

    db["last_msg_id"] = max_msg_id
    db["last_sync_added"] = added_count
    db["last_sync_dup"] = dup_count
    db["savedAt"] = datetime.now(WIB).isoformat()

    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

    print(f"[✓] Selesai: +{added_count} FP baru, {dup_count} duplikat dilewati.")

if __name__ == "__main__":
    asyncio.run(main())
