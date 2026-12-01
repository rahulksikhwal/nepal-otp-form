"""Generate the print and share QR files for a deployed HTTPS URL."""
import argparse
from urllib.parse import urlsplit

import qrcode
from qrcode.image.svg import SvgPathFillImage

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("url", help="Final HTTPS form URL")
args = parser.parse_args()
url = urlsplit(args.url)
if url.scheme != "https" or not url.hostname or url.username or url.password:
    parser.error("Use the final HTTPS form link.")
qr = qrcode.QRCode(box_size=12, border=4)
qr.add_data(args.url)
qr.make(fit=True)
qr.make_image().save("form-qr.png")
qr.make_image(image_factory=SvgPathFillImage).save("form-qr.svg")
print("Created form-qr.png and form-qr.svg.")
