async def handle(self, msg: Message) -> None:
    if (prior := self.seen.get(msg.message_id)) is not None:
        await self.reply_with(prior)                 # idempotent redelivery
        return
    result = await self.process(msg)
    self.seen.put(msg.message_id, result, ttl_s=3600)
    await self.reply_with(result)
