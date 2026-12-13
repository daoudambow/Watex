
from pathlib import Path
from PIL import Image, ImageOps

STATIC_DIR = Path("static")
MAX_WIDTH = 1000
QUALITY = 78

EXTENSIONS = {".jpg", ".jpeg", ".png"}


def optimize_images():
    if not STATIC_DIR.exists():
        print("Dossier static introuvable.")
        return

    total_before = 0
    total_after = 0
    count = 0

    for file_path in STATIC_DIR.rglob("*"):
        if file_path.suffix.lower() not in EXTENSIONS:
            continue

        target_path = file_path.with_suffix(".webp")

        try:
            with Image.open(file_path) as original:
                img = ImageOps.exif_transpose(original)

                has_alpha = (
                    "A" in img.getbands()
                    or "transparency" in img.info
                )

                if img.width > MAX_WIDTH:
                    ratio = MAX_WIDTH / img.width
                    new_height = int(img.height * ratio)

                    img = img.resize(
                        (MAX_WIDTH, new_height),
                        Image.Resampling.LANCZOS
                    )

                img = img.convert("RGBA" if has_alpha else "RGB")

                img.save(
                    target_path,
                    "WEBP",
                    quality=QUALITY,
                    method=6
                )

            old_size = file_path.stat().st_size
            new_size = target_path.stat().st_size

            total_before += old_size
            total_after += new_size
            count += 1

            gain = (1 - new_size / old_size) * 100

            print(
                f"OK : {file_path.name} -> "
                f"{target_path.name} | Gain : {gain:.1f}%"
            )

        except Exception as exc:
            print(f"ERREUR : {file_path} : {exc}")

    print("\n--- BILAN WATEX ---")
    print(f"Images traitées : {count}")
    print(f"Poids initial : {total_before / 1024:.1f} Ko")
    print(f"Poids WebP : {total_after / 1024:.1f} Ko")

    if total_before:
        gain = (1 - total_after / total_before) * 100
        print(f"Réduction globale : {gain:.1f}%")


if __name__ == "__main__":
    optimize_images()
