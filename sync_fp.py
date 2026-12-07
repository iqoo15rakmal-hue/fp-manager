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

API_ID = int(os.environ["TG_API_ID"].strip())
API_HASH = os.environ["TG_API_HASH"].strip()
SESSION_STR = os.environ["TG_SESSION"].strip()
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
    """Menyimpan data_fp.json dan langsung push ke branch main tanpa tertahan"""
    db["savedAt"] = datetime.now(WIB).isoformat()
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    try:
        subprocess.run(["git", "add", DB_FILE], check=False)
        res = subprocess.run(["git", "commit", "-m", commit_msg], capture_output=True, text=True)
        if res.returncode == 0:
            subprocess.run(["git", "pull", "--rebase", "origin", "main"], check=False)
            subprocess.run(["git", "push", "origin", "main"], check=False)
    except Exception as e:
        print(f"[!] Gagal push live progress: {e}")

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

def ringkas_fp(fp_str):
    parts = fp_str.split("|")
    if len(parts) >= 5:
        return f"{parts[0][:14]}...|...{parts[-3][-8:]}|{parts[-2]}|{parts[-1]}"
    return fp_str[:36] + "..."

def ambil_nama_file(msg):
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

async def cari_entity_bot(client, target_str, catat_log):
    """Mencari chat bot SHP Tools secara otomatis meskipun TARGET_BOT salah ketik"""
    # 1. Cari langsung berdasarkan pesan "Fingerprint spesial!" di seluruh Telegram
    try:
        async for msg in client.iter_messages(None, search="Fingerprint spesial!", limit=3):
            if msg and msg.chat_id:
                chat = await msg.get_chat()
                nama = getattr(chat, "first_name", None) or getattr(chat, "title", "Bot SHP")
                catat_log(f"Auto-detect berhasil menemukan chat: {nama}")
                return chat
    except Exception:
        pass

    # 2. Cari dari daftar dialog teratas
    dialogs = await client.get_dialogs(limit=200)
    target_clean = target_str.lstrip("@").lower()
    for d in dialogs:
        uname = (getattr(d.entity, "username", None) or "").lower()
        title = (d.name or "").lower()
        if (target_clean and (uname == target_clean or target_clean in title)) or "shp" in title:
            return d.entity

    return await client.get_entity(target_str)

async def main():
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
        print(baris, flush=True)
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

    catat_log("Menghubungkan ke server Telegram...")
    update_status(True, 3, "Menghubungkan ke akun Telegram...", 0, 0)
    push_ke_github(db, "Mulai koneksi Telegram")

    client = TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH)
    await client.connect()

    if not await client.is_user_authorized():
        catat_log("ERROR: TG_SESSION tidak valid/kadaluarsa! Harap buat ulang StringSession di Colab.")
        update_status(False, 100, "ERROR: TG_SESSION tidak valid", 0, 0)
        push_ke_github(db, "Error TG_SESSION")
        await client.disconnect()
        return

    try:
        bot_entity = await cari_entity_bot(client, TARGET_BOT, catat_log)
        nama_bot = getattr(bot_entity, "first_name", None) or getattr(bot_entity, "title", "SHP Tools")
        catat_log(f"Terhubung ke chat '{nama_bot}'. Mengumpulkan transaksi sejak awal 2026...")
        update_status(True, 6, f"Mengumpulkan daftar pesan dari {nama_bot}...", 0, 0)
        push_ke_github(db, "Mengumpulkan transaksi")
    except Exception as e:
        catat_log(f"ERROR: Gagal menemukan chat bot ({e}). Cek secret TARGET_BOT.")
        update_status(False, 100, f"Gagal menemukan bot: {e}", 0, 0)
        push_ke_github(db, "Error bot tidak ditemukan")
        await client.disconnect()
        return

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
    catat_log(f"Ditemukan {total_kandidat} pesan/file .TXT transaksi yang akan dipindai.")
    update_status(True, 10, f"Memulai ekstraksi {total_kandidat} transaksi...", 0, total_kandidat)
    push_ke_github(db, f"Ditemukan {total_kandidat} transaksi")

    last_push_time = time.time()

    for idx_pesan, (msg, teks, nama_file, is_fp_file) in enumerate(kandidat_pesan, start=1):
        persen = min(99, max(10, int((idx_pesan / max(1, total_kandidat)) * 100)))
        waktu_wib = msg.date.astimezone(WIB)
        folder_bulan = waktu_wib.strftime("%Y-%m")
        date_label = f"{waktu_wib.day:02d} {BULAN_PENDEK[waktu_wib.month]} {waktu_wib.year}"
        trx_id = ekstrak_trx(teks, nama_file)

        baris_mentah = []
        if is_fp_file:
            catat_log(f"📄 [{idx_pesan}/{total_kandidat}] File: {nama_file} ({date_label})")
            try:
                file_bytes = await asyncio.wait_for(msg.download_media(bytes), timeout=20.0)
                if file_bytes:
                    baris_mentah.extend(file_bytes.decode("utf-8", errors="ignore").splitlines())
            except Exception as e:
                catat_log(f"   [!] Gagal unduh file {nama_file}: {e}")
        else:
            catat_log(f"💬 [{idx_pesan}/{total_kandidat}] Teks: {trx_id or 'FP Satuan'} ({date_label})")
            teks_bersih = re.sub(r"([A-Za-z0-9+/=])\r?\n([A-Za-z0-9+/|])", r"\1\2", teks)
            baris_mentah.extend(teks_bersih.splitlines())

        for idx_baris, baris in enumerate(baris_mentah):
            fp_valid = validasi_baris_fp(baris)
            if not fp_valid:
                continue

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

        # Kirim update live ke layar Mini App setiap 4 detik
        if time.time() - last_push_time >= 4.0:
            push_ke_github(db, f"Progress scan {persen}% (+{added_count} FP)")
            last_push_time = time.time()

    db["last_msg_id"] = max_msg_id
    db["last_sync_added"] = added_count
    db["last_sync_dup"] = dup_count
    catat_log(f"✅ Selesai 100%! +{added_count} FP baru masuk, {dup_count} duplikat dilewati.")
    update_status(False, 100, f"Selesai (+{added_count} FP baru, {dup_count} duplikat)", total_kandidat, total_kandidat)
    push_ke_github(db, f"Selesai scan: +{added_count} FP baru")
    await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
