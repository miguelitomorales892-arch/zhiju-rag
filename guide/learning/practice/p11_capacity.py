"""先观察有界队列，再在固定时钟下调试真实的问答熔断器。"""

import asyncio
from unittest.mock import patch

from zhiju.model_gateway.chat import ChatCircuit, ChatModelError


async def demo(capacity: int) -> None:
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=capacity)
    trying = asyncio.Event()

    async def send_second() -> None:
        trying.set()
        await queue.put("B")

    await queue.put("A")
    task = asyncio.create_task(send_second())
    await trying.wait()
    print("before", queue.qsize(), task.done())
    first = await queue.get()
    print("first", first)
    await task
    print("after", queue.qsize(), task.done())
    second = await queue.get()
    print("second", second)
    assert (first, second) == ("A", "B")


def simulate_failure(code: str) -> None:
    circuit = ChatCircuit()
    # 仅固定被测模块的时钟，停在断点上阅读多久都不会耗尽冷却期。
    with patch("zhiju.model_gateway.chat.monotonic", return_value=1000) as clock:
        for number in range(1, 5):
            try:
                with circuit.call():
                    raise ChatModelError("offline", code)
            except ChatModelError as error:
                print(number, error.code)

        clock.return_value = 1061
        with circuit.call():
            print("允许发起下一次调用")
        circuit.check_available()


if __name__ == "__main__":
    asyncio.run(demo(capacity=1))
    simulate_failure("unavailable")
