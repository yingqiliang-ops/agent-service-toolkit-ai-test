# Login lock requirement

After five consecutive failed login attempts, the account must be locked for 30 minutes.

During the lock window:

- the correct password must still be rejected;
- the API should return HTTP 423;
- the response body should include a `locked_until` field.

Additional rules:

- a successful login resets the failed-attempt counter;
- nonexistent users should not increment the failed-attempt counter for real accounts;
- failed attempts from different devices should share the same account-level counter.

