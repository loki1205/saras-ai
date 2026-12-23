from saras.types import EventBus


async def test_close_gets_through_a_full_queue():
    bus = EventBus(maxsize=2)
    it = bus.subscribe()
    bus.publish(1)
    bus.publish(2)
    bus.close()  # used to raise QueueFull, and the reader then waited forever
    got = [x async for x in it]
    assert got == [2]  # the oldest was dropped to make room for the end marker
