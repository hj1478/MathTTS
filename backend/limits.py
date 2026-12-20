import io
import ipaddress
import re

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MULTIPART_SLACK = 64 * 1024
MAX_PIXELS = 40_000_000

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"BM", ".bmp"),
    (b"II*\x00", ".tif"),
    (b"MM\x00*", ".tif"),
)


def sniff_image(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    for sig, ext in _SIGNATURES:
        if data.startswith(sig):
            return ext
    return None


def is_heic(data):
    return data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"heim",
                                                    b"heis", b"mif1", b"msf1", b"avif")


def check_decodes(data):
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            im.verify()
    except Exception as e:
        return f"{type(e).__name__}"
    if w * h > MAX_PIXELS:
        return f"too many pixels ({w}x{h})"
    return None


_QUOTA = re.compile(r"\b429\b|too many requests|quota", re.IGNORECASE)


def is_quota_error(detail):
    return bool(_QUOTA.search(detail or ""))


def client_key(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6 and addr.ipv4_mapped:
        return str(addr.ipv4_mapped)
    if addr.version == 6:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def slot_keys(ip, now, limit, window_s=3600):
    # modal.Dict has no increment or compare-and-set, only put(skip_if_exists=True): one key per slot.
    bucket = int(now // window_s)
    return [f"{ip}|{bucket}|{i}" for i in range(limit)]


def retry_after(now, window_s=3600):
    return int((now // window_s + 1) * window_s - now) + 1


def slot_bucket(key):
    parts = key.split("|")
    return int(parts[-2]) if len(parts) >= 3 and parts[-2].isdigit() else None
