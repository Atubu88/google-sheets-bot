"""Regression tests for photo errors in product views."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto
from aiogram.types import BufferedInputFile

from services.product_card_sender import _download_imgbb_photo, send_product_view

IMGBB_URL = "https://i.ibb.co/example/photo.jpg"
JPEG = b"\xff\xd8\xfftest\xff\xd9"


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

    async def test_imgbb_rejection_retries_as_uploaded_file(self):
        uploaded = BufferedInputFile(JPEG, filename="product.jpg")
        self.send_photo.side_effect = [self.rejected("failed to get HTTP URL content"), self.photo_message]
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock(return_value=uploaded)) as download:
            self.assertIs(await self.send(IMGBB_URL), self.photo_message)
        download.assert_awaited_once_with(IMGBB_URL, "123")
        self.assertEqual(self.send_photo.await_count, 2)
        self.assertEqual(self.send_photo.await_args.kwargs, {
            "photo": uploaded, "caption": self.caption, "reply_markup": self.markup, "parse_mode": "HTML",
        })
        self.send_text.assert_not_awaited()

    async def test_working_imgbb_url_is_not_downloaded_again(self):
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock()) as download:
            self.assertIs(await self.send(IMGBB_URL), self.photo_message)
        download.assert_not_awaited()
        self.send_photo.assert_awaited_once()
        self.send_text.assert_not_awaited()

    async def test_invalid_dimensions_do_not_trigger_download(self):
        self.send_photo.side_effect = self.rejected("PHOTO_INVALID_DIMENSIONS")
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock()) as download:
            self.assertIs(await self.send(IMGBB_URL), self.text_message)
        download.assert_not_awaited()
        self.assert_text_fallback()

    async def test_failed_imgbb_download_keeps_text_fallback(self):
        self.send_photo.side_effect = self.rejected("failed to get HTTP URL content")
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock(return_value=None)):
            self.assertIs(await self.send(IMGBB_URL), self.text_message)
        self.send_photo.assert_awaited_once()
        self.assert_text_fallback()

    async def test_rejected_upload_keeps_text_fallback(self):
        self.send_photo.side_effect = [self.rejected("wrong type of the web page content"), self.rejected("IMAGE_PROCESS_FAILED")]
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock(return_value=BufferedInputFile(JPEG, "product.jpg"))):
            self.assertIs(await self.send(IMGBB_URL), self.text_message)
        self.assert_text_fallback()

    async def test_retry_forbidden_does_not_send_text(self):
        self.send_photo.side_effect = [self.rejected("failed to get HTTP URL content"), None]
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock(return_value=BufferedInputFile(JPEG, "product.jpg"))):
            self.assertIsNone(await self.send(IMGBB_URL))
        self.send_text.assert_not_awaited()

    async def test_unrelated_upload_error_still_propagates(self):
        self.send_photo.side_effect = [self.rejected("failed to get HTTP URL content"), self.rejected("can't parse entities")]
        with patch("services.product_card_sender._download_imgbb_photo", new=AsyncMock(return_value=BufferedInputFile(JPEG, "product.jpg"))):
            with self.assertRaises(TelegramBadRequest):
                await self.send(IMGBB_URL)
        self.send_text.assert_not_awaited()


class ImageDownloadTests(unittest.IsolatedAsyncioTestCase):
    def fake_session(self, *, status=200, content_type="image/jpeg", chunks=(JPEG,), content_length=None):
        async def stream(_chunk_size):
            for chunk in chunks:
                yield chunk

        response = SimpleNamespace(status=status, content_type=content_type, content_length=content_length,
                                   content=SimpleNamespace(iter_chunked=stream))
        session = MagicMock()
        session.__aenter__.return_value = session
        session.get.return_value.__aenter__.return_value = response
        return session

    async def test_downloads_jpeg_without_redirects(self):
        session = self.fake_session()
        with patch("services.product_card_sender.aiohttp.ClientSession", return_value=session) as factory:
            photo = await _download_imgbb_photo(IMGBB_URL, "123")
        self.assertIsInstance(photo, BufferedInputFile)
        self.assertEqual(photo.data, JPEG)
        self.assertEqual(photo.filename, "product.jpg")
        session.get.assert_called_once_with(IMGBB_URL, allow_redirects=False)
        self.assertEqual(factory.call_args.kwargs["timeout"].total, 5)

    async def test_other_urls_never_fetch_from_server(self):
        with patch("services.product_card_sender.aiohttp.ClientSession") as factory:
            for url in ("http://i.ibb.co/a.jpg", "https://i.ibb.co.evil.example/a.jpg", "https://i.ibb.co@127.0.0.1/a.jpg", "https://ibb.co/page", "https://169.254.169.254/a.jpg"):
                with self.subTest(url=url):
                    self.assertIsNone(await _download_imgbb_photo(url, "123"))
        factory.assert_not_called()

    async def test_invalid_or_unavailable_images_are_not_uploaded(self):
        for args in ({"status": 302}, {"status": 404}, {"content_type": "text/html"}, {"chunks": (b"not an image",)}, {"content_length": 11 * 1024 * 1024}):
            with self.subTest(args=args):
                with patch("services.product_card_sender.aiohttp.ClientSession", return_value=self.fake_session(**args)):
                    self.assertIsNone(await _download_imgbb_photo(IMGBB_URL, "123"))

    async def test_stream_limit_even_without_content_length(self):
        with patch("services.product_card_sender._MAX_PHOTO_BYTES", 8):
            with patch("services.product_card_sender.aiohttp.ClientSession", return_value=self.fake_session(chunks=(b"\xff\xd8\xff123", b"456"))):
                self.assertIsNone(await _download_imgbb_photo(IMGBB_URL, "123"))

    async def test_network_and_timeout_errors_are_safe(self):
        for error in (aiohttp.ClientConnectionError(), TimeoutError()):
            session = self.fake_session()
            session.get.return_value.__aenter__.side_effect = error
            with patch("services.product_card_sender.aiohttp.ClientSession", return_value=session):
                self.assertIsNone(await _download_imgbb_photo(IMGBB_URL, "123"))


if __name__ == "__main__":
    unittest.main()
