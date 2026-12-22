def login(self, account: str, ctx) -> ActionResult:
    cred = ctx.secrets.get(account, requester=ctx.run_id)   # audited
    if cred is None:
        return ActionResult.refused(f"no credential named {account!r}")
    fields = self.locate_login_fields()                     # from the observation
    self.driver.type_secret(fields.user, cred.username)     # never logged
    self.driver.type_secret(fields.password, cred.password)
    self.driver.click_handle(fields.submit)
    return self.settle(expect="signed in")
