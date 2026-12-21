"""Local, bounded OCR. No external service receives the PDF."""
import subprocess
import tempfile
from pathlib import Path

def recognize_page(data, page, timeout=20):
    with tempfile.TemporaryDirectory(prefix="berja-ocr-") as directory:
        source=Path(directory)/"source.pdf"
        source.write_bytes(data)
        image=Path(directory)/"page"
        subprocess.run(["pdftoppm","-f",str(page),"-l",str(page),"-scale-to","2000","-singlefile","-gray","-png",str(source),str(image)],check=True,timeout=timeout,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        result=subprocess.run(["tesseract",str(image)+".png","stdout","-l","eng+rus+uzb","--psm","3"],check=True,timeout=timeout,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        return result.stdout[:100000].decode("utf-8","replace").strip()
