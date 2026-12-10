"""MinIO / S3 DBA checks per bucket: public access, versioning (recovery from deletes and overwrites),
default encryption at rest (GDPR), lifecycle rules on big buckets. S3 calls are signed with AWS
Signature V4 using only the standard library. Fixes are `mc` commands (alias "myminio")."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
from urllib.parse import quote

import requests

from engine.telemetry.probes import issue

LIFECYCLE_BYTES = 10 * 1024 ** 3   # buckets this big without expiry rules: suggest lifecycle
REGION = "us-east-1"               # MinIO's default; signatures only need it to match the server's


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def s3_get(base: str, access: str, secret: str, path: str, query: str, verify: bool = True,
           now: dt.datetime | None = None) -> requests.Response:
    """Signed GET (SigV4, empty body). query is the canonical query string, e.g. 'versioning='.
    now: the SERVER's time (S3 rejects signatures more than 15 minutes off its own clock)."""
    now = now or dt.datetime.utcnow()
    amz, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    host = base.split("://", 1)[1]
    payload = hashlib.sha256(b"").hexdigest()
    canonical = "\n".join(["GET", quote(path), query, f"host:{host}", f"x-amz-content-sha256:{payload}", f"x-amz-date:{amz}", "",
                           "host;x-amz-content-sha256;x-amz-date", payload])
    scope = f"{day}/{REGION}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = _sign(_sign(_sign(_sign(f"AWS4{secret}".encode(), day), REGION), "s3"), "aws4_request")
    auth = (f"AWS4-HMAC-SHA256 Credential={access}/{scope}, SignedHeaders=host;x-amz-content-sha256;x-amz-date, "
            f"Signature={hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()}")
    return requests.get(f"{base}{quote(path)}?{query}", timeout=6, verify=verify,
                        headers={"x-amz-date": amz, "x-amz-content-sha256": payload, "Authorization": auth})


def bucket_checks(base: str, conn: dict, inventory: list[dict]) -> list[dict]:
    """Adds public / versioning / encrypted / lifecycle columns to the bucket rows; returns findings."""
    verify = not (conn.get("options") or {}).get("tls_insecure")
    access, secret = conn.get("username"), conn.get("password")
    server_now, skew_s = server_time(base, verify)
    public, unversioned, unencrypted, no_lifecycle = [], [], [], []
    for row in inventory:
        b = row["name"]
        try:
            row["public"] = "yes" if requests.get(f"{base}/{b}?list-type=2&max-keys=1", timeout=5, verify=verify).status_code == 200 else "no"
        except requests.RequestException:
            row["public"] = None
        if row["public"] == "yes":
            public.append(b)
        if not (access and secret):
            continue
        try:
            v = s3_get(base, access, secret, f"/{b}", "versioning=", verify, server_now)
            row["versioning"] = "on" if v.ok and "<Status>Enabled</Status>" in v.text else "suspended" if "Suspended" in v.text else "off" if v.ok else None
            e = s3_get(base, access, secret, f"/{b}", "encryption=", verify, server_now)
            row["encrypted"] = "yes" if e.status_code == 200 else "no" if e.status_code == 404 else None
            lc = s3_get(base, access, secret, f"/{b}", "lifecycle=", verify, server_now)
            row["lifecycle"] = "yes" if lc.status_code == 200 else "no" if lc.status_code == 404 else None
        except requests.RequestException:
            continue
        if row.get("versioning") in ("off", "suspended") and (row.get("objects") or 0) > 0:
            unversioned.append(b)
        if row.get("encrypted") == "no" and (row.get("objects") or 0) > 0:
            unencrypted.append(b)
        if row.get("lifecycle") == "no" and (row.get("size_bytes") or 0) >= LIFECYCLE_BYTES:
            no_lifecycle.append(b)
    out = clock_issue(skew_s)
    if public:
        out.append(issue("public_buckets", "critical", f"{len(public)} bucket(s) can be listed by anyone",
                         f"{len(public)} حاوية يمكن لأي شخص سرد محتواها",
                         "Anonymous requests can list: " + ", ".join(public) + ". Anyone on the network can see and usually download the files.",
                         "الطلبات المجهولة يمكنها سرد: " + "، ".join(public) + ". أي شخص على الشبكة يرى الملفات وغالبًا ينزّلها.",
                         "Remove anonymous access unless the bucket is meant to be public; share single files with pre-signed links.",
                         "أزل الوصول المجهول ما لم تكن الحاوية عامة عمدًا؛ شارك الملفات المفردة بروابط موقّعة مسبقًا.",
                         fix="\n".join(f"mc anonymous set none myminio/{b}" for b in public), area="security", value=len(public)))
    if unversioned:
        out.append(issue("no_versioning", "warning", f"{len(unversioned)} bucket(s) cannot undo deletes", f"{len(unversioned)} حاوية لا يمكنها التراجع عن الحذف",
                         "Versioning is off on: " + ", ".join(unversioned) + ". A deleted or overwritten object is gone for good (ransomware, mistakes).",
                         "الإصدارات متوقفة في: " + "، ".join(unversioned) + ". الكائن المحذوف أو المستبدل يضيع نهائيًا (فدية، أخطاء).",
                         "Enable versioning, and add a lifecycle rule that expires old versions so space stays bounded.",
                         "فعّل الإصدارات وأضف قاعدة دورة حياة تُنهي الإصدارات القديمة كي تبقى المساحة محدودة.",
                         fix="\n".join(f"mc version enable myminio/{b}\nmc ilm rule add myminio/{b} --noncurrent-expire-days 30" for b in unversioned),
                         area="resilience", value=len(unversioned)))
    if unencrypted:
        out.append(issue("no_encryption", "info", f"{len(unencrypted)} bucket(s) not encrypted at rest", f"{len(unencrypted)} حاوية غير مشفرة على القرص",
                         "No default encryption on: " + ", ".join(unencrypted) + ". Under GDPR, personal data at rest should be encrypted.",
                         "لا تشفير افتراضي في: " + "، ".join(unencrypted) + ". وفق GDPR يجب تشفير البيانات الشخصية المخزنة.",
                         "Configure a KMS for MinIO (KES or MINIO_KMS_SECRET_KEY), then turn on default SSE for each bucket.",
                         "اضبط KMS لـ MinIO (KES أو MINIO_KMS_SECRET_KEY) ثم فعّل SSE الافتراضي لكل حاوية.",
                         fix="\n".join(f"mc encrypt set sse-s3 myminio/{b}" for b in unencrypted), horizon="3_6_months", area="security",
                         value=len(unencrypted)))
    if no_lifecycle:
        out.append(issue("no_lifecycle", "info", f"{len(no_lifecycle)} large bucket(s) keep everything forever",
                         f"{len(no_lifecycle)} حاوية كبيرة تحتفظ بكل شيء للأبد",
                         "No lifecycle rules on: " + ", ".join(no_lifecycle) + ". Space only grows.",
                         "لا قواعد دورة حياة في: " + "، ".join(no_lifecycle) + ". المساحة تزيد فقط.",
                         "Expire or tier data you no longer need (logs, temporary exports, old backups).",
                         "أنهِ أو انقل البيانات غير المطلوبة (السجلات والتصديرات المؤقتة والنسخ القديمة).",
                         fix="\n".join(f"mc ilm rule add myminio/{b} --expire-days 90 --prefix <folder>/" for b in no_lifecycle),
                         horizon="1_3_months", area="capacity", value=len(no_lifecycle)))
    return out


def server_time(base: str, verify: bool = True) -> tuple[dt.datetime | None, float | None]:
    """The server's clock (HTTP Date header) and its offset from ours in seconds."""
    from email.utils import parsedate_to_datetime
    try:
        date = requests.get(f"{base}/minio/health/live", timeout=5, verify=verify).headers.get("Date")
        server = parsedate_to_datetime(date).replace(tzinfo=None) if date else None
    except (requests.RequestException, TypeError, ValueError):
        return None, None
    return server, (server - dt.datetime.utcnow()).total_seconds() if server else None


def clock_issue(skew_s: float | None, limit_s: int = 120) -> list[dict]:
    if skew_s is None or abs(skew_s) < limit_s:
        return []
    ahead = skew_s > 0
    mins = abs(skew_s) / 60
    return [issue("clock_skew", "warning", f"Server clock is {mins:.0f} minutes {'ahead' if ahead else 'behind'}",
                  f"ساعة الخادم {'متقدمة' if ahead else 'متأخرة'} {mins:.0f} دقيقة",
                  "Timestamps it records are wrong, signed requests (S3 clients, tokens) start failing beyond 15 minutes, and logs no longer line up with other systems.",
                  "الطوابع الزمنية المسجلة خاطئة، والطلبات الموقّعة (عملاء S3 والرموز) تفشل بعد 15 دقيقة، والسجلات لا تتطابق مع الأنظمة الأخرى.",
                  "Synchronise the host with NTP (chrony / systemd-timesyncd, or the hypervisor's time service).",
                  "زامن الخادم مع NTP (chrony أو systemd-timesyncd أو خدمة الوقت في المضيف الافتراضي).",
                  fix="# on the host\nsudo timedatectl set-ntp true\ntimedatectl status    # 'System clock synchronized: yes'\n"
                      "# macOS: sudo sntp -sS time.apple.com  (or your internal NTP server)",
                  area="configuration", value=round(skew_s))]


def setup_alias(base: str, access: str | None) -> str:
    """The one-time line every fix above assumes."""
    return f"mc alias set myminio {base} {access or '<access-key>'} <secret-key>"
