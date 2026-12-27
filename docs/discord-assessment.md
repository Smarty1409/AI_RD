# Discord voice feasibility · separate assessment

No Discord integration, account authorization, token collection or voice
connection was implemented or tested.

A user joining a configured voice channel and a bot joining as a separate
participant have different identities and permissions. Discord's
[automated account policy](https://support.discord.com/hc/en-us/articles/115002192352-Automated-User-Accounts-Self-Bots)
prohibits automating a normal account outside the permitted OAuth2 and
bot interfaces. Do not collect a personal account token or use a browser
session to automate a normal user's voice connection.

Discord's [OAuth2 scope documentation](https://docs.discord.com/developers/topics/oauth2)
restricts local client RPC scopes including voice control to approved
partners. Before designing a user-join feature, establish whether Discord
offers an authorized integration for this specific operation and account.
Opening a link alone would not verify voice membership.

A future [bot application](https://docs.discord.com/developers/quick-start/getting-started)
would need separate authorization and server permissions. It would join
as itself. Any future design should require an explicit server and channel
allowlist, live membership evidence, cancellation, immediate disconnect
and separate consent for microphone capture or transmission. No Discord
work is part of the YouTube grant.
