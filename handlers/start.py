"""Handlers related to the /start command."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from functools import partial

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from handlers.buy import (
    build_product_caption,
    remember_product_card,
    reset_product_cards,
    remember_welcome_message,
)
from services.product_card_sender import send_product_view
from services.product_service import ProductService, Product
from services.safe_sender import SafeSender
from services.user_service import UserService
import logging

logger = logging.getLogger(__name__)

router = Router()


async def _send_product_card(
    message: Message,
    product: Product,
    safe_sender: SafeSender,
) -> Message | None:
    keyboard = InlineKeyboardBuilder()
    keyboard.button(text="Купити", callback_data=f"buy:{product.id}")

    return await send_product_view(
        partial(safe_sender.answer_photo, message),
        partial(safe_sender.answer, message),
        product_id=product.id,
        photo=product.photo_url,
        caption=build_product_caption(product),
        reply_markup=keyboard.as_markup(),
    )


@router.message(CommandStart())
async def start_handler(
    message: Message,
    product_service: ProductService,
    user_service: UserService,
    safe_sender: SafeSender,
) -> None:
    user = message.from_user

    # --- Сохраняем пользователя В ФОНЕ (и не ломаем webhook) ---
    if user:
        async def safe_save():
            try:
                await user_service.ensure_user_record(
                    user_id=user.id,
                    chat_id=message.chat.id,
                    username=user.username,
                    first_name=user.first_name,
                    created_at=datetime.now(timezone.utc),
                )
            except Exception as e:
                logger.warning("Failed to save user: %s", e)

        # важно: не роняем webhook

        asyncio.create_task(safe_save())

    name = user.first_name if user and user.first_name else ""
    name_part = f", {name}" if name else ""

    welcome = await safe_sender.answer(
        message,
        f"""
👋 Вітаємо{name_part}!
Ми підготували для вас найкращі акції сьогодні.
Оберіть товар нижче та оформіть замовлення у кілька кліків ⬇️
        """.strip()
    )

    if welcome:
        remember_welcome_message(message.chat.id, welcome.message_id)

    # 🔥 ВАЖНО: берём ТОЛЬКО из cache
    products = await product_service.get_products()


    if not products:
        await safe_sender.answer(
            message,
            "Наразі немає доступних товарів. Завітайте пізніше!",
        )
        return

    await asyncio.sleep(1.0)

    reset_product_cards(message.chat.id)

    for product in products:
        msg = await _send_product_card(message, product, safe_sender)
        if msg:
            remember_product_card(message.chat.id, product, msg.message_id)
