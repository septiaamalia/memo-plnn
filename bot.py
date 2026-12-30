import io
import json
import re
from datetime import datetime
from PIL import Image
import gspread
from google.oauth2.service_account import Credentials
from google import genai
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

# ================== KONFIGURASI ==================
TELEGRAM_TOKEN = "9128746098:AAENATxegmK5REIlNXjePR8OULVbMvcRTMY"
GEMINI_API_KEY = "AQ.Ab8RN6KpqgEqvTyghsyTXgHB1OJ97F-2y03T4ZQDYPCcC74bBg"
SPREADSHEET_ID = "1tIJGZ0rtykMMDH-zZXDqF6opQd_JK1u6bcNmxmWC9IU"
WORKSHEET_NAME = "Form Responses 1"
CREDENTIALS_FILE = "credentials.json"
# =================================================

client = genai.Client(api_key=GEMINI_API_KEY)
MODEL_NAME = "models/gemini-3.5-flash-lite"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# Menyimpan sementara hasil scan per user sebelum dikonfirmasi "simpan"
pending_data = {}

def get_sheet():
    creds = Credentials.from_service_account_file(CREDENTIALS_FILE, scopes=SCOPES)
    gc = gspread.authorize(creds)
    return gc.open_by_key(SPREADSHEET_ID).worksheet(WORKSHEET_NAME)

PROMPT = """
Foto ini adalah formulir MEMO GANGGUAN PLN (UP3 Surabaya Barat / ULP Taman).
Jika foto miring atau terbalik, baca sesuai orientasi dokumen yang benar.

Ekstrak data ke dalam JSON valid dan SESUAIKAN NILAINYA agar seragam dengan format database berikut:
- "tanggal": Ambil dari "Tanggal:" di bawah judul MEMO GANGGUAN, format YYYY-MM-DD.
- "id_pelanggan": Ambil dari poin "7. ID Pelanggan" (angka saja).
- "no_memo": Ambil dari "No. 0xxxxx" di kanan atas, HAPUS angka nol di depan (contoh: 041497 -> "41497").
- "kode_gangguan": Tulisan tangan kanan atas yang diawali G atau K diikuti angka panjang (contoh: G5126122510291).
- "nama_pelanggan": Ambil dari poin "4. Nama Pemakai yang Terganggu".
- "jenis_gangguan": WAJIB pilih salah satu yang paling sesuai:
  * "kWh Meter Rusak/Error/Blank/Terbakar/Macet"
  * "MCB Rusak/Terbakar"
- "material_terganggu": WAJIB huruf kapital/baku, pilih atau sesuaikan:
  * "KWH METER PRABAYAR"
  * "KWH METER PASCABAYAR"
  * "KWH METER AMI"
  * "MCB 2 Ampere", "MCB 4 Ampere", "MCB 6 Ampere", "MCB 10 Ampere", "MCB 16 Ampere", "MCB 20 Ampere" (sesuaikan angkanya).
- "tindakan_perbaikan": WAJIB sesuaikan dengan pilihan baku berikut:
  * "SAMBUNG LANGSUNG / VB"
  * "LANGSUNG DIGANTI"
  (Jika benar-benar berbeda, tulis singkat dan jelas.)
- "daya": ANGKA SAJA tanpa titik dan tanpa tulisan VA (contoh: 16.500 VA -> "16500", 1.300 VA -> "1300").
- "no_hp": Nomor telepon di poin "1. Dilaporkan oleh ... telepon No:" (angka saja).
- "petugas": Gabungkan nama petugas di bawah "Tanda tangan Petugas" dengan format HURUF KAPITAL dipisah " / " (contoh: "ROUF / YOGA" atau "ISMAIL / ZANUAR").

Jika suatu field tidak terbaca atau kosong, isi dengan "".
Balas HANYA dengan objek JSON tanpa markdown atau penjelasan tambahan.
"""

def bersihkan_json(teks: str) -> dict:
    teks = re.sub(r"^```(?:json)?\s*|\s*```$", "", teks.strip(), flags=re.IGNORECASE)
    return json.loads(teks)

def format_preview(data: dict) -> str:
    return (
        "📋 *Hasil Bacaan Memo (Belum Disimpan)*\n\n"
        f"• `tanggal`: {data.get('tanggal', '-')}\n"
        f"• `id_pelanggan`: {data.get('id_pelanggan', '-')}\n"
        f"• `no_memo`: {data.get('no_memo', '-')}\n"
        f"• `kode_gangguan`: {data.get('kode_gangguan', '-')}\n"
        f"• `nama`: {data.get('nama_pelanggan', '-')}\n"
        f"• `jenis`: {data.get('jenis_gangguan', '-')}\n"
        f"• `material`: {data.get('material_terganggu', '-')}\n"
        f"• `tindakan`: {data.get('tindakan_perbaikan', '-')}\n"
        f"• `daya`: {data.get('daya', '-')}\n"
        f"• `hp`: {data.get('no_hp', '-')}\n"
        f"• `petugas`: {data.get('petugas', '-')}\n\n"
        "✏️ *Cara Edit:* balas `edit <field> <nilai baru>`\n"
        "Contoh: `edit daya 1300` atau `edit nama Pak Budi`\n"
        "✅ Balas **`simpan`** untuk memasukkan ke Google Sheets.\n"
        "❌ Balas **`batal`** untuk membatalkan."
    )

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    await update.message.reply_text("⏳ Foto diterima, sedang dibaca oleh Gemini AI...")

    try:
        photo = update.message.photo[-1]
        tg_file = await context.bot.get_file(photo.file_id)
        photo_bytes = await tg_file.download_as_bytearray()
        image = Image.open(io.BytesIO(photo_bytes))

        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=[PROMPT, image],
        )
        data = bersihkan_json(response.text)
        data["no_memo"] = str(data.get("no_memo", "")).lstrip("0")

        # Simpan sementara ke memory bot
        pending_data[user_id] = data
        await update.message.reply_text(format_preview(data), parse_mode="Markdown")

    except json.JSONDecodeError:
        await update.message.reply_text(
            f"⚠️ AI gagal memformat JSON. Hasil mentah:\n\n{response.text[:3500]}"
        )
    except Exception as e:
        await update.message.reply_text(f"❌ Terjadi error: {e}")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text.strip()
    lower = text.lower()

    if user_id not in pending_data:
        return

    # Pemetaan kata kunci pendek -> key dictionary
    field_map = {
        "tanggal": "tanggal",
        "id": "id_pelanggan",
        "id_pelanggan": "id_pelanggan",
        "memo": "no_memo",
        "no_memo": "no_memo",
        "kode": "kode_gangguan",
        "kode_gangguan": "kode_gangguan",
        "nama": "nama_pelanggan",
        "jenis": "jenis_gangguan",
        "material": "material_terganggu",
        "tindakan": "tindakan_perbaikan",
        "daya": "daya",
        "hp": "no_hp",
        "petugas": "petugas",
    }

    if lower.startswith("edit "):
        parts = text.split(maxsplit=2)
        if len(parts) < 3:
            await update.message.reply_text("Format salah. Contoh: `edit daya 1300`", parse_mode="Markdown")
            return

        key_input = parts[1].lower()
        new_value = parts[2].strip()

        if key_input not in field_map:
            await update.message.reply_text(
                f"Field `{key_input}` tidak dikenal. Gunakan: tanggal, id_pelanggan, no_memo, kode_gangguan, nama, jenis, material, tindakan, daya, hp, petugas."
            )
            return

        target_key = field_map[key_input]
        if target_key == "no_memo":
            new_value = new_value.lstrip("0")
        elif target_key == "petugas":
            new_value = new_value.upper()

        pending_data[user_id][target_key] = new_value
        await update.message.reply_text(
            f"✅ `{target_key}` berhasil diubah!\n\n" + format_preview(pending_data[user_id]),
            parse_mode="Markdown",
        )

    elif lower == "simpan":
        data = pending_data[user_id]
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        row = [
            timestamp,                              # Column 1
            data.get("tanggal", ""),                # TANGGAL
            data.get("id_pelanggan", ""),           # ID PELANGGAN / NO.METER
            str(data.get("no_memo", "")).lstrip("0"),  # NO.MEMO
            data.get("kode_gangguan", ""),          # KODE GANGGUAN / KELUHAN
            data.get("nama_pelanggan", ""),         # Nama Pelanggan
            data.get("jenis_gangguan", ""),         # Jenis Gangguan
            data.get("material_terganggu", ""),     # MATERIAL YANG TERGANGGU
            data.get("tindakan_perbaikan", ""),     # Tindakan Perbaikan
            data.get("daya", ""),                   # Daya (angka saja)
            data.get("no_hp", ""),                  # NO. HP / TELEPON PELANGGAN
            data.get("petugas", ""),                # Petugas (format PETUGAS 1 / PETUGAS 2)
            "",                                     # Petugas 2 (dikosongkan karena digabung)
            "",                                     # FOTO LEMBAR MEMO GANGGUAN
            "",                                     # PETUGAS TINDAK LANJUT
            "",                                     # TANGGAL TINDAK LANJUT
            "",                                     # CT
        ]
        try:
            sheet = get_sheet()
            sheet.append_row(row, value_input_option="USER_ENTERED")
            del pending_data[user_id]
            await update.message.reply_text("✅ Data berhasil disimpan ke Google Sheets!")
        except Exception as e:
            await update.message.reply_text(f"❌ Gagal menyimpan ke Google Sheets: {e}")

    elif lower == "batal":
        del pending_data[user_id]
        await update.message.reply_text("🗑️ Data dibatalkan, tidak disimpan ke spreadsheet.")

def main():
    app = (
        Application.builder()
        .token(TELEGRAM_TOKEN)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .build()
    )
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Bot Telegram + Google Sheets (dengan fitur Edit) aktif...")
    app.run_polling()

if __name__ == "__main__":
    main()