"""Regression coverage for catalog and order flow with unavailable photos."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto
from aiogram.types import BufferedInputFile, CallbackQuery

from handlers import buy, order, start
from services.product_service import Product


class ProductViewsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.chat_id = 123
        self.addCleanup(buy.reset_product_cards, self.chat_id)
        self.addCleanup(buy.clear_selected_product, self.chat_id)
        self.addCleanup(buy._welcome_messages.pop, self.chat_id, None)
        self.bad = Product("bad", "Bad photo", "", "", "https://example.com/bad", None, "100")
        self.good = Product("good", "Good photo", "", "", "https://example.com/good.jpg", None, "200")
        self.products = SimpleNamespace(get_products=AsyncMock(return_value=[self.bad, self.good]))
        self.sender = SimpleNamespace(
            answer=AsyncMock(side_effect=[SimpleNamespace(message_id=1), SimpleNamespace(message_id=2)]),
            answer_photo=AsyncMock(side_effect=[self.photo_error(), SimpleNamespace(message_id=3)]),
            send_photo=AsyncMock(side_effect=[self.photo_error(), SimpleNamespace(message_id=3)]),
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=2)),
        )
        self.bot = SimpleNamespace(
            delete_message=AsyncMock(),
            edit_message_text=AsyncMock(),
            edit_message_media=AsyncMock(),
            edit_message_caption=AsyncMock(),
        )
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=self.chat_id),
            bot=self.bot,
            from_user=None,
            message_id=1,
            photo=None,
        )
        self.callback = MagicMock(spec=CallbackQuery)
        self.callback.message = self.message
        self.callback.from_user = SimpleNamespace(id=456)
        self.callback.answer = AsyncMock()

    @staticmethod
    def photo_error():
        return TelegramBadRequest(
            method=SendPhoto(chat_id=123, photo="https://example.com/bad"),
            message="Bad Request: failed to get HTTP URL content",
        )

    def assert_catalog(self):
        cards = buy._product_cards[self.chat_id]
        self.assertEqual([(card.product.id, card.message_id) for card in cards], [("bad", 2), ("good", 3)])

    async def test_start_keeps_both_products(self):
        with patch.object(start.asyncio, "sleep", new=AsyncMock()):
            await start.start_handler(self.message, self.products, None, self.sender)
        self.assert_catalog()
        self.assertEqual(self.sender.answer_photo.await_count, 2)
        fallback = self.sender.answer.await_args.kwargs
        self.assertEqual(fallback["reply_markup"].inline_keyboard[0][0].callback_data, "buy:bad")

    async def test_start_retries_imgbb_photo_and_keeps_both_products(self):
        self.bad.photo_url = "https://i.ibb.co/example/photo.jpg"
        uploaded = BufferedInputFile(b"image", filename="product.jpg")
        self.sender.answer_photo.side_effect = [self.photo_error(), SimpleNamespace(message_id=2), SimpleNamespace(message_id=3)]
        with patch.object(start.asyncio, "sleep", new=AsyncMock()), patch(
            "services.product_card_sender._download_imgbb_photo", new=AsyncMock(return_value=uploaded),
        ):
            await start.start_handler(self.message, self.products, None, self.sender)
        self.assert_catalog()
        self.assertEqual(self.sender.answer_photo.await_count, 3)
        retry = self.sender.answer_photo.await_args_list[1].kwargs
        self.assertIs(retry["photo"], uploaded)
        self.assertEqual(retry["reply_markup"].inline_keyboard[0][0].callback_data, "buy:bad")
        self.assertEqual(self.sender.answer.await_count, 1)  # Only the welcome message.

    async def test_cancel_keeps_both_products(self):
        await buy.cancel_order_callback(self.callback, self.products, self.sender)
        self.assert_catalog()
        self.assertEqual(self.sender.send_photo.await_count, 2)

    async def test_text_selection_can_enter_order_and_go_back(self):
        self.callback.data = "buy:bad"
        with TemporaryDirectory() as directory:
            with patch.object(buy, "IMAGES_DIR", Path(directory)):
                await buy.buy_product_callback(self.callback, self.products, self.sender)

        self.assertIs(buy.get_selected_product(self.chat_id, 2), self.bad)
        self.assertEqual(self.sender.send_message.await_count, 2)
        self.message.message_id = 2
        data = {}
        async def clear():
            data.clear()
        async def update_data(**kwargs):
            data.update(kwargs)
        state = SimpleNamespace(
            clear=AsyncMock(side_effect=clear),
            get_data=AsyncMock(side_effect=lambda: dict(data)),
            update_data=AsyncMock(side_effect=update_data),
            set_state=AsyncMock(),
        )
        customer = SimpleNamespace(get_customer=AsyncMock(return_value=None))
        await order.confirm_order_callback(self.callback, state, customer)
        self.assertTrue(data["text_only"])
        self.assertEqual(data["product_id"], "bad")
        self.bot.edit_message_text.assert_awaited_once()
        self.bot.edit_message_media.assert_not_awaited()
        self.bot.edit_message_caption.assert_not_awaited()

        await order.back_to_product_card(self.callback, state)
        self.assertEqual(self.bot.edit_message_text.await_count, 2)
        self.assertEqual(self.bot.edit_message_text.await_args.kwargs["text"], buy.build_product_caption(self.bad))

    async def test_regular_photo_order_uses_media(self):
        self.message.photo = [object()]
        buy.remember_selected_product(self.chat_id, self.good, 1)
        data = {}
        async def update_data(**kwargs):
            data.update(kwargs)
        state = SimpleNamespace(
            clear=AsyncMock(),
            get_data=AsyncMock(side_effect=lambda: dict(data)),
            update_data=AsyncMock(side_effect=update_data),
            set_state=AsyncMock(),
        )
        customer = SimpleNamespace(get_customer=AsyncMock(return_value=None))
        with TemporaryDirectory() as directory:
            Path(directory, "step_name.jpg").touch()
            with patch.object(order, "IMAGES_DIR", Path(directory)):
                await order.confirm_order_callback(self.callback, state, customer)
        self.assertFalse(data["text_only"])
        self.bot.edit_message_media.assert_awaited_once()
        self.bot.edit_message_text.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
