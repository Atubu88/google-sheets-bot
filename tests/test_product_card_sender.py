"""Regression tests for photo errors in product views."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto

from services.product_card_sender import send_product_view


class ProductCardSenderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.photo_message = SimpleNamespace(message_id=101)
        self.text_message = SimpleNamespace(message_id=102)
        self.send_photo = AsyncMock(return_value=self.photo_message)
        self.send_text = AsyncMock(return_value=self.text_message)
        self.markup = object()
        self.caption = "<b>Product</b>\nЦіна: 100 грн"

    async def send(self, photo="https://example.com/image.jpg"):
        return await send_product_view(
            self.send_photo,
            self.send_text,
            product_id="123",
            photo=photo,
            caption=self.caption,
            reply_markup=self.markup,
        )

    def assert_text_fallback(self):
        self.send_text.assert_awaited_once()
        kwargs = self.send_text.await_args.kwargs
        self.assertEqual(kwargs["text"], self.caption)
        self.assertIs(kwargs["reply_markup"], self.markup)
        self.assertEqual(kwargs["parse_mode"], "HTML")
        self.assertTrue(kwargs["link_preview_options"].is_disabled)

    def rejected(self, reason):
        return TelegramBadRequest(
            method=SendPhoto(chat_id=1, photo="https://example.com/photo"),
            message=f"Bad Request: {reason}",
        )

    async def test_valid_photo_unchanged(self):
        self.assertIs(await self.send("  https://example.com/image.jpg  "), self.photo_message)
        self.send_photo.assert_awaited_once_with(
            photo="https://example.com/image.jpg",
            caption=self.caption,
            reply_markup=self.markup,
            parse_mode="HTML",
        )
        self.send_text.assert_not_awaited()

    async def test_wrong_content_type(self):
        self.send_photo.side_effect = self.rejected("wrong type of the web page content")
        self.assertIs(await self.send(), self.text_message)
        self.assert_text_fallback()

    async def test_failed_http_download(self):
        self.send_photo.side_effect = self.rejected("failed to get HTTP URL content")
        self.assertIs(await self.send(), self.text_message)
        self.assert_text_fallback()

    async def test_missing_photo(self):
        self.assertIs(await self.send("   "), self.text_message)
        self.send_photo.assert_not_awaited()
        self.assert_text_fallback()

    async def test_next_product_after_failed_photo(self):
        self.send_photo.side_effect = [
            self.rejected("failed to get HTTP URL content"),
            self.photo_message,
        ]
        self.assertIs(await self.send(), self.text_message)
        self.assertIs(await self.send(), self.photo_message)
        self.assertEqual(self.send_photo.await_count, 2)
        self.assert_text_fallback()

    async def test_blocked_user_does_not_get_second_send(self):
        self.send_photo.return_value = None
        self.assertIsNone(await self.send())
        self.send_text.assert_not_awaited()

    async def test_other_bad_request_is_not_hidden(self):
        self.send_photo.side_effect = self.rejected("can't parse entities")
        with self.assertRaises(TelegramBadRequest):
            await self.send()
        self.send_text.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
