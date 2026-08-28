import pytest
from unittest.mock import AsyncMock, patch
from wbb.core.decorators.errors import capture_err, split_limits

def test_split_limits():
    short_text = "hello world"
    assert split_limits(short_text) == ["hello world"]

    long_text = "a" * 3000
    chunks = split_limits(long_text)
    assert len(chunks) > 1

@pytest.mark.asyncio
async def test_capture_err_handles_missing_log_group():
    dummy_message = AsyncMock()
    dummy_message.from_user.id = 123
    dummy_message.chat.id = 456
    dummy_message.text = "/test"

    @capture_err
    async def sample_handler(client, message):
        raise ValueError("Something went wrong")

    with patch("wbb.core.decorators.errors.LOG_GROUP_ID", 0):
        with pytest.raises(ValueError, match="Something went wrong"):
            await sample_handler(None, dummy_message)
