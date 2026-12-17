"""Send a product view even when Telegram cannot retrieve its photo."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, LinkPreviewOptions, Message

logger = logging.getLogger(__name__)

# Only photo-specific rejections trigger fallback. Caption/keyboard errors
# and transient network failures must retain their normal error handling.
_PHOTO_ERRORS = (
    "wrong type of the web page content",
    "failed to get http url content",
    "wrong file identifier/http url specified",
    "invalid file http url specified",
    "wrong remote file identifier specified",
    "photo_invalid_dimensions",
    "image_process_failed",
    "file is too big",
)

_URL_FETCH_ERRORS = _PHOTO_ERRORS[:4]
_MAX_PHOTO_BYTES = 10 * 1024 * 1024
_PHOTO_FORMATS = {
    "image/jpeg": (b"\xff\xd8\xff", "product.jpg"),
    "image/png": (b"\x89PNG\r\n\x1a\n", "product.png"),
}


def _photo_error(exc: TelegramBadRequest) -> str | None:
    return next((error for error in _PHOTO_ERRORS if error in exc.message.lower()), None)


async def _download_imgbb_photo(photo: str, product_id: str) -> BufferedInputFile | None:
    # Only the known direct image host is allowed for server-side requests.
    # Do not follow redirects or fetch arbitrary URLs from the spreadsheet.
    try:
        url = urlsplit(photo)
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc.lower() != "i.ibb.co":
        return None

    try:
        timeout = aiohttp.ClientTimeout(total=5, connect=3)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(photo, allow_redirects=False) as response:
                image_format = _PHOTO_FORMATS.get(response.content_type)
                if response.status != 200 or image_format is None:
                    logger.warning("Product %s photo download returned HTTP %s or unsupported content", product_id, response.status)
                    return None
                if response.content_length is not None and response.content_length > _MAX_PHOTO_BYTES:
                    return None
                data = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    if len(data) + len(chunk) > _MAX_PHOTO_BYTES:
                        return None
                    data.extend(chunk)
                signature, filename = image_format
                if not data.startswith(signature):
                    return None
                return BufferedInputFile(bytes(data), filename=filename)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        logger.warning("Product %s photo download failed: %s", product_id, type(exc).__name__)
        return None


async def send_product_view(
    send_photo: Callable[..., Awaitable[Message | None]],
    send_text: Callable[..., Awaitable[Message | None]],
    *,
    product_id: str,
    photo: Any,
    caption: str,
    reply_markup: Any,
) -> Message | None:
    if isinstance(photo, str):
        photo = photo.strip()

    if photo:
        try:
            return await send_photo(
                photo=photo,
                caption=caption,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
        except TelegramBadRequest as exc:
            reason = _photo_error(exc)
            if reason is None:
                raise
            logger.warning("Product %s photo rejected: %s", product_id, reason)
            if isinstance(photo, str) and reason in _URL_FETCH_ERRORS:
                downloaded = await _download_imgbb_photo(photo, product_id)
                if downloaded is not None:
                    try:
                        sent = await send_photo(
                            photo=downloaded,
                            caption=caption,
                            reply_markup=reply_markup,
                            parse_mode="HTML",
                        )
                        if sent is not None:
                            logger.info("Product %s photo sent after server download", product_id)
                        return sent
                    except TelegramBadRequest as upload_exc:
                        upload_reason = _photo_error(upload_exc)
                        if upload_reason is None:
                            raise
                        logger.warning("Product %s uploaded photo rejected: %s", product_id, upload_reason)
    else:
        logger.warning("Product %s has no photo", product_id)

    return await send_text(
        text=caption,
        reply_markup=reply_markup,
        parse_mode="HTML",
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )
