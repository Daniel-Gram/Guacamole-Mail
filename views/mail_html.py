"""HTML for the reading pane: mail bodies and the empty-state placeholder."""

import base64
import html as _html
import re

from views import theme

# Qt can't show HTML larger than ~2 MB through setHtml.
MAX_HTML_BYTES = 2_000_000

MAIL_BASE_STYLE = (
    '<meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<style>'
    'html,body{background:#ffffff;}'
    'body{margin:12px;font-family:Arial,Helvetica,sans-serif;word-wrap:break-word;}'
    'img{max-width:100%;height:auto;}'
    'pre{white-space:pre-wrap;font-family:Arial,Helvetica,sans-serif;font-size:14px;'
    'line-height:1.5;color:#2B2B23;margin:0;}'
    '</style>'
)


def too_big_for_html(body_html):
    return len((body_html or "").encode("utf-8", "ignore")) > MAX_HTML_BYTES


def wrap_mail_html(body_html):
    """Adds basic styling without changing the mail's own layout."""
    head = re.search(r"<head[^>]*>", body_html, re.IGNORECASE)
    if head:
        return body_html[:head.end()] + MAIL_BASE_STYLE + body_html[head.end():]
    return "<!doctype html><html><head>" + MAIL_BASE_STYLE + "</head><body>" + body_html + "</body></html>"


# Inline images are embedded as data: URIs; this keeps the page under MAX_HTML_BYTES
INLINE_IMAGES_BUDGET = 1_500_000

_CID_RE = re.compile(r"cid:([^\s\"'<>)]+)", re.IGNORECASE)


def inline_images(body_html, images, budget=INLINE_IMAGES_BUDGET):
    """
    Replaces cid: references (images sent inside the mail) with data: URIs.
    images: dicts with content_id, content_type and data. Images past the size budget are left out.
    """
    if not body_html or not images:
        return body_html
    by_cid = {img["content_id"].lower(): img for img in images if img.get("content_id")}
    uris = {}
    used = 0
    for cid, img in by_cid.items():
        uri = f"data:{img.get('content_type') or 'application/octet-stream'};base64," + \
              base64.b64encode(img["data"]).decode("ascii")
        if used + len(uri) > budget:
            continue
        used += len(uri)
        uris[cid] = uri

    def replace(match):
        return uris.get(match.group(1).lower(), match.group(0))
    return _CID_RE.sub(replace, body_html)


def plain_text_html(text):
    return wrap_mail_html("<pre>" + _html.escape(text or "") + "</pre>")


def empty_state_html(title, subtitle):
    """Friendly placeholder page with the avocado logo."""
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        "html,body{height:100%;margin:0;background:#ffffff;}"
        "body{display:flex;align-items:center;justify-content:center;"
        "font-family:Arial,Helvetica,sans-serif;text-align:center;}"
        f"h2{{color:{theme.TEXT};font-size:18px;margin:16px 0 6px;}}"
        f"p{{color:{theme.TEXT_MUTED};font-size:13px;margin:0;}}"
        "svg{width:96px;height:96px;opacity:.9;}"
        "</style></head><body><div>"
        f"{theme.AVOCADO_LOGO}<h2>{_html.escape(title)}</h2><p>{_html.escape(subtitle)}</p>"
        "</div></body></html>"
    )
