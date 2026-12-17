"""Send a product view even when Telegram cannot retrieve its photo."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import LinkPreviewOptions, Message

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
            reason = next(
                (error for error in _PHOTO_ERRORS if error in exc.message.lower()),
                None,
            )
            if reason is None:
                raise
            logger.warning("Product %s photo rejected: %s", product_id, reason)
    else:
        logger.warning("Product %s has no photo", product_id)

    return await send_text(
        text=caption,
        reply_markup=reply_markup,
        parse_mode="HTML",
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )
