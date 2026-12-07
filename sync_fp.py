import os
import re
import time
import json
import asyncio
import traceback
import subprocess
from datetime import datetime, timezone, timedelta
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeFilename, InputMessagesFilterDocument

# Pembersih otomatis input Secrets agar tidak crash jika ada spasi/baris baru
raw_api_id = re.sub(r"\D", "", os.environ.get("TG_API_ID", "37622663"))
API_ID = int(raw_api_id) if raw_api_id else 37622663
API_HASH = os.environ.get("TG_API_HASH", "").strip()

raw_sess = os.environ.get("TG_SESSION", "").strip().replace("\n", "").replace("\r", "")
m_sess = re.search(r"(1[A-Za-z0-9+/=_-]{100,})", raw_sess)
SESSION_STR = m_sess.group(1) if m_sess else raw_sess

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
        print(f"[!] Gagal push: {e}")

def validasi_baris_fp(raw_line):
    line = str(raw_line or "").strip()
    if not line or "|" not in line or len(line) < 50:
        return None
    if not re.search(r"[A-Za-z0-9+/]{20,}={0,2}", line):
        return None
    if len(line.split("|")) < 5:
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
    # 1. Cek dari daftar dialog aktif (sekalian memuat cache akun)
    dialogs = await client.get_dialogs(limit=150)
    target_clean = target_str.lstrip("@").lower()

    for d in dialogs:
        uname = (getattr(d.entity, "username", None) or "").lower()
        title = (d.name or "").lower()
        if (target_clean and (uname == target_clean or target_clean in title)) or "shp tools" in title:
            catat_log(f"Ditemukan chat bot dari dialog: {d.name} (@{uname or '-'})")
            return d.entity

    # 2. Cari otomatis dari pesan "Fingerprint spesial!" di seluruh chat
    async for msg in client.iter_messages(None, search="Fingerprint spesial", limit=5):
        if msg and msg.chat_id:
            chat = await msg.get_chat()
            nama = getattr(chat, "first_name", None) or getattr(chat, "title", "SHP Tools")
            catat_log(f"Auto-detect menemukan chat: {nama}")
            return chat

    # 3. Fallback ke get_entity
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
        if len(live_logs) > 90:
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

    client = None
    try:
        catat_log("Menghubungkan ke server Telegram (Mode Turbo Paralel)...")
        update_status(True, 5, "Menghubungkan ke akun Telegram...", 0, 0)

        client = TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH)
        await client.connect()

        if not await client.is_user_authorized():
            raise RuntimeError("TG_SESSION tidak valid atau sudah logout. Buat ulang StringSession di Google Colab.")

        bot_entity = await cari_entity_bot(client, TARGET_BOT, catat_log)
        catat_log("Mengambil daftar transaksi dengan Filter Server-Side Telegram...")

        # Tarik pesan dengan filter server-side (jauh lebih cepat daripada iterasi manual semua chat)
        pesan_map = {}
        async for msg in client.iter_messages(bot_entity, search="Fingerprint spesial", min_id=min_id):
            if not msg.out:
                pesan_map[msg.id] = msg

        async for msg in client.iter_messages(bot_entity, filter=InputMessagesFilterDocument, min_id=min_id):
            if not msg.out and ambil_nama_file(msg).lower().endswith(".txt"):
                pesan_map[msg.id] = msg

        # Urutkan dari yang paling lama ke paling baru
        daftar_pesan = [pesan_map[mid] for mid in sorted(pesan_map.keys())]
        total_kandidat = len(daftar_pesan)

        catat_log(f"Ditemukan {total_kandidat} transaksi fingerprint. Memulai ekstraksi paralel...")
        update_status(True, 15, f"Memproses {total_kandidat} transaksi secara paralel...", 0, total_kandidat)
        push_ke_github(db, f"Mulai ekstraksi {total_kandidat} transaksi")

        # Semaphore untuk mengunduh hingga 12 file .TXT secara bersamaan (paralel)
        sem = asyncio.Semaphore(12)

        async def ekstrak_isi_pesan(msg):
            teks = msg.raw_text or ""
            nama_file = ambil_nama_file(msg)
            is_fp_file = nama_file.lower().endswith(".txt")
            baris_mentah = []

            if is_fp_file:
                async with sem:
                    try:
                        file_bytes = await asyncio.wait_for(msg.download_media(bytes), timeout=25.0)
                        if file_bytes:
                            baris_mentah.extend(file_bytes.decode("utf-8", errors="ignore").splitlines())
                    except Exception as e:
                        return (msg, teks, nama_file, is_fp_file, [], str(e))
            else:
                teks_bersih = re.sub(r"([A-Za-z0-9+/=])\r?\n([A-Za-z0-9+/|])", r"\1\2", teks)
                baris_mentah.extend(teks_bersih.splitlines())

            return (msg, teks, nama_file, is_fp_file, baris_mentah, None)

        # Proses dalam batch per 35 transaksi agar sangat cepat & tetap update persen ke layar
        UKURAN_BATCH = 35
        last_push_time = time.time()

        for start_idx in range(0, total_kandidat, UKURAN_BATCH):
            batch_msgs = daftar_pesan[start_idx:start_idx + UKURAN_BATCH]
            hasil_batch = await asyncio.gather(*(ekstrak_isi_pesan(m) for m in batch_msgs))

            for offset, (msg, teks, nama_file, is_fp_file, baris_mentah, err_dl) in enumerate(hasil_batch, start=1):
                idx_pesan = start_idx + offset
                if msg.id > max_msg_id:
                    max_msg_id = msg.id

                persen = min(99, max(15, int((idx_pesan / max(1, total_kandidat)) * 100)))
                waktu_wib = msg.date.astimezone(WIB)
                folder_bulan = waktu_wib.strftime("%Y-%m")
                date_label = f"{waktu_wib.day:02d} {BULAN_PENDEK[waktu_wib.month]} {waktu_wib.year}"
                trx_id = ekstrak_trx(teks, nama_file)

                if err_dl:
                    catat_log(f"⚠️ [{idx_pesan}/{total_kandidat}] Gagal unduh {nama_file}: {err_dl}")
                    continue

                fp_baru_pesan = 0
                fp_dup_pesan = 0
                contoh_preview = ""

                for idx_baris, baris in enumerate(baris_mentah):
                    fp_valid = validasi_baris_fp(baris)
                    if not fp_valid:
                        continue

                    contoh_preview = ringkas_fp(fp_valid)
                    if fp_valid in existing_fps:
                        dup_count += 1
                        fp_dup_pesan += 1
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
                        fp_baru_pesan += 1

                jenis = f"📄 {nama_file}" if is_fp_file else f"💬 Teks {trx_id or 'Satuan'}"
                if fp_baru_pesan > 0 or fp_dup_pesan > 0:
                    catat_log(f"[{idx_pesan}/{total_kandidat}] {jenis} ({folder_bulan}) -> +{fp_baru_pesan} Baru, {fp_dup_pesan} Dup | {contoh_preview}")
                    update_status(True, persen, f"{trx_id or folder_bulan}: {contoh_preview}", idx_pesan, total_kandidat)

            # Push ke GitHub setiap selesai 1 batch (jika sudah lewat 4 detik)
            if time.time() - last_push_time >= 4.0:
                push_ke_github(db, f"Turbo scan {persen}% (+{added_count} FP)")
                last_push_time = time.time()

        db["last_msg_id"] = max_msg_id
        db["last_sync_added"] = added_count
        db["last_sync_dup"] = dup_count
        catat_log(f"✅ SELESAI 100%! Total +{added_count} FP baru masuk ke folder bulan, {dup_count} duplikat dilewati.")
        update_status(False, 100, f"Selesai (+{added_count} FP baru, {dup_count} duplikat)", total_kandidat, total_kandidat)
        push_ke_github(db, f"Selesai scan: +{added_count} FP baru")

    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}"
        catat_log(f"❌ [ERROR DETAIL] {err_msg}")
        print(traceback.format_exc(), flush=True)
        update_status(False, 100, f"ERROR: {err_msg}", 0, 0)
        push_ke_github(db, "Log error pemindaian")
    finally:
        if client:
            await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
