from pathlib import Path
import barcode
from barcode.writer import ImageWriter
from database import get_connection, init_db

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "barcodes"
OUTPUT_DIR.mkdir(exist_ok=True)


def create_barcode_images():
    init_db()
    conn = get_connection()
    medicines = conn.execute("SELECT med_code, name, barcode FROM medicines ORDER BY compartment ASC").fetchall()
    conn.close()

    code128 = barcode.get_barcode_class("code128")
    writer_options = {
        "module_width": 0.4,
        "module_height": 18.0,
        "quiet_zone": 6.5,
        "font_size": 12,
        "text_distance": 5.0,
        "write_text": True,
    }

    for med in medicines:
        code_value = med["barcode"] or med["med_code"]
        img = code128(code_value, writer=ImageWriter())
        saved_path = img.save(str(OUTPUT_DIR / code_value), options=writer_options)
        print(f"Generated barcode for {med['name']}: {saved_path}")


if __name__ == "__main__":
    create_barcode_images()
