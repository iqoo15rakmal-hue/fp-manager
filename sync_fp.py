import os
import re
import time
import json
import asyncio
import subprocess
from datetime import datetime, timezone, timedelta
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeFilename

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
SESSION_STR = os.environ["TG_SESSION"]
TARGET_BOT = os.environ.get("TARGET_BOT", "").strip()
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
        "items": [],
        "scan_status": {}
    }

def push_ke_github(db, commit_msg="Update progress scan FP"):
    """Menyimpan data_fp.json dan langsung push ke GitHub agar terbaca real-time di Mini App"""
    db["savedAt"] = datetime.now(WIB).isoformat()
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    try:
        subprocess.run(["git", "add", DB_FILE], check=False)
        status = subprocess.run(["git", " status", "--porcelain"], capture_output=True, text=True)
        if status.stdout.strip():
            subprocess.run(["git", "commit", "-m", commit_msg], check=False)
            subprocess.run(["git", "pull", "--rebase", "origin", "main"], check=False)
            subprocess.run(["git", "push", "origin", "main"], check=False)
    except Exception as e:
        print(f"[!] Gagal push live progress: {e}")

def validasi_baris_fp(raw_line):
    """Mengecek apakah baris teks adalah format fingerprint SHP Tools yang valid"""
    line = str(raw_line or "").strip()
    if not line or "|" not in line or len(line) < 50:
        return None
    if not re.search(r"[A-Za-z0-9+/]{20,}={0,2}", line):
        return None
    parts = line.split("|")
    if len(parts) < 5:
        return None
    return line

def ringkas_fp(fp_str):
    """Membuat tampilan kode FP ringkas untuk log real-time"""
    parts = fp_str.split("|")
    if len(parts) >= 5:
        return f"{parts[0][:16]}...|...{parts[-3][-10:]}|{parts[-2]}|{parts[-1]}"
    return fp_str[:38] + "..."

def ambil_nama_file(msg):
    """Mengambil nama file dari dokumen Telegram secara akurat"""
    if msg.file and msg.file.name:
        return msg.file.name
    if msg.document and msg.document.attributes:
        for attr in msg.document.attributes:
            if isinstance(attr, DocumentAttributeFilename):
                return attr.file_name
    return ""

def ekstrak_trx(teks, nama_file=""):
    for sumber in (teks, nama_file):
        cocok = re.search(r"(TRX-[A-Z0-9]+)", sumber or "", re.IGNORECASE)
        if cocok:
            return cocok.group(1).upper()
    return ""

async def cari_entity_bot(client, target_str):
    """Mencari chat bot SHP Tools dari daftar dialog agar tidak gagal pada StringSession baru"""
    dialogs = await client.get_dialogs(limit=250)
    target_clean = target_str.lstrip("@").lower()

    # 1. Cocokkan dengan username atau judul chat sesuai TARGET_BOT
    for d in dialogs:
        entity = d.entity
        uname = getattr(entity, "username", None) or ""
        title = d.name or ""
        if target_clean and (uname.lower() == target_clean or target_clean in title.lower()):
            return entity

    # 2. Fallback otomatis: cari bot yang bernama "SHP Tools"
    for d in dialogs:
        title = (d.name or "").lower()
        if "shp tools" in title or "shp" in title:
            return d.entity

    # 3. Coba panggil langsung jika belum ada di dialog teratas
    return await client.get_entity(target_str)

async def main():
    # Siapkan konfigurasi git untuk live-push progress
    subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=False)
    subprocess.run(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], check=False)

    db = load_db()
    existing_fps = {item["fp"] for item in db["items"] if isinstance(item, dict) and "fp" in item}
    min_id = int(db.get("last_msg_id", 0))
    max_msg_id = min_id
    added_count = 0
    dup_count = 0
    live_logs = []

    def catat_log(pesan):
        waktu = datetime.now(WIB).strftime("%H:%M:%S")
        baris = f"[{waktu}] {pesan}"
        print(baris)
        live_logs.append(baris)
        if len(live_logs) > 80:
            del live_logs[0]

    def update_status(running, percent, current_fp, scanned, total):
        db["scan_status"] = {
            "running": running,
            "percent": percent,
            "scanned_msgs": scanned,
            "total_msgs": total,
            "added": added_count,
            "dup": dup_count,
            "current_fp": current_fp,
            "updated_at": datetime.now(WIB).isoformat(),
            "logs": list(live_logs)
        }

    catat_log(f"Menghubungkan ke Telegram & mencari chat bot ({TARGET_BOT or 'SHP Tools'})...")
    update_status(True, 2, "Menghubungkan ke Telegram...", 0, 0)
    push_ke_github(db, "Mulai pemindaian FP")

    async with TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH) as client:
        try:
            bot_entity = await cari_entity_bot(client, TARGET_BOT)
            nama_bot = getattr(bot_entity, "first_name", None) or getattr(bot_entity, "title", TARGET_BOT)
            catat_log(f"Chat bot ditemukan: {nama_bot}. Mengambil daftar pesan pembelian...")
        except Exception as e:
            catat_log(f"ERROR: Chat bot '{TARGET_BOT}' tidak ditemukan ({e}). Pastikan secret TARGET_BOT benar.")
            update_status(False, 100, "Gagal menemukan chat bot", 0, 0)
            push_ke_github(db, "Error bot tidak ditemukan")
            return

        # Kumpulkan semua pesan kandidat sejak min_id (atau sejak awal 2026)
        kandidat_pesan = []
        async for msg in client.iter_messages(bot_entity, min_id=min_id, reverse=True):
            if msg.id > max_msg_id:
                max_msg_id = msg.id
            if msg.out:
                continue

            teks = msg.raw_text or ""
            nama_file = ambil_nama_file(msg)
            is_fp_text = ("fingerprint spesial" in teks.lower()) or ("|" in teks and "==" in teks)
            is_fp_file = nama_file.lower().endswith(".txt")

            if is_fp_text or is_fp_file:
                kandidat_pesan.append((msg, teks, nama_file, is_fp_file))

        total_kandidat = len(kandidat_pesan)
        catat_log(f"Ditemukan {total_kandidat} pesan/file transaksi yang akan diperiksa.")
        update_status(True, 5, f"Memulai cek {total_kandidat} transaksi...", 0, total_kandidat)
        push_ke_github(db, f"Ditemukan {total_kandidat} transaksi")

        last_push_time = time.time()

        for idx_pesan, (msg, teks, nama_file, is_fp_file) in enumerate(kandidat_pesan, start=1):
            persen = min(99, max(5, int((idx_pesan / max(1, total_kandidat)) * 100)))
            waktu_wib = msg.date.astimezone(WIB)
            folder_bulan = waktu_wib.strftime("%Y-%m")
            date_label = f"{waktu_wib.day:02d} {BULAN_PENDEK[waktu_wib.month]} {waktu_wib.year}"
            trx_id = ekstrak_trx(teks, nama_file)

            baris_mentah = []
            if is_fp_file:
                catat_log(f"📄 [{idx_pesan}/{total_kandidat}] Membaca file: {nama_file} ({date_label})")
                file_bytes = await msg.download_media(bytes)
                if file_bytes:
                    isi_file = file_bytes.decode("utf-8", errors="ignore")
                    baris_mentah.extend(isi_file.splitlines())
            else:
                catat_log(f"💬 [{idx_pesan}/{total_kandidat}] Membaca teks: {trx_id or 'Tanpa TRX'} ({date_label})")
                # Gabungkan baris apabila ada string base64 yang terpotong ganti baris di pesan teks
                teks_bersih = re.sub(r"([A-Za-z0-9+/=])\r?\n([A-Za-z0-9+/|])", r"\1\2", teks)
                baris_mentah.extend(teks_bersih.splitlines())

            fp_ditemukan_di_pesan = 0
            for idx_baris, baris in enumerate(baris_mentah):
                fp_valid = validasi_baris_fp(baris)
                if not fp_valid:
                    continue

                fp_ditemukan_di_pesan += 1
                preview = ringkas_fp(fp_valid)

                if fp_valid in existing_fps:
                    dup_count += 1
                    catat_log(f"   ⏭ [DUPLIKAT] {trx_id or folder_bulan} | {preview}")
                    update_status(True, persen, f"Duplikat: {preview}", idx_pesan, total_kandidat)
                else:
                    existing_fps.add(fp_valid)
                    db["items"].append({
                        "id": f"fp_{msg.id}_{idx_baris}",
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
                    catat_log(f"   ✔ [BARU -> {folder_bulan}] {trx_id or 'FP'} | {preview}")
                    update_status(True, persen, f"Baru ({folder_bulan}): {preview}", idx_pesan, total_kandidat)

            # Push ke GitHub setiap 4 detik agar persen & log tampil real-time di Mini App
            if time.time() - last_push_time >= 4.0:
                push_ke_github(db, f"Progress scan {persen}% (+{added_count} FP)")
                last_push_time = time.time()

    db["last_msg_id"] = max_msg_id
    db["last_sync_added"] = added_count
    db["last_sync_dup"] = dup_count
    catat_log(f"✅ Selesai 100%! +{added_count} FP baru ditambahkan, {dup_count} duplikat dilewati.")
    update_status(False, 100, f"Selesai (+{added_count} FP baru, {dup_count} duplikat)", total_kandidat, total_kandidat)
    push_ke_github(db, f"Selesai scan: +{added_count} FP baru")

if __name__ == "__main__":
    asyncio.run(main())
