Webhook payload fixtures for Bitbucket Cloud.

Shapes copied from Atlassian's "Event payloads" page
(https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/, read 2026-12-30): the repo:push
`push.changes[]` object (new/old/created/forced/closed/commits/truncated), the pullrequest:* envelope
`{actor, pullrequest, repository}`, and the Pull Request and Repository entities, including the
documented 12-character `source.commit.hash`. Hashes, uuids and URLs are the page's own examples or
placeholders. None of this was captured from a live Bitbucket account.

The signature vector in the tests (secret `It's a Secret to Everybody`, body `Hello World!`) is from
https://support.atlassian.com/bitbucket-cloud/docs/manage-webhooks/.

Not on those pages, so guessed: the `diagnostics:ping` event key, and a null `source.repository`.
`pullrequest:updated` is documented as "a user updates a pull request": it is not limited to new
commits, which `pullrequest_updated_title_only.json` represents.
