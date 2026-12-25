# People: accounts, links and leaving

An administrator looks after the accounts of the installation in **Settings →
People**. Nobody else sees the page. This guide says what each button does to a
person and to their work. The commands for whoever runs the server are in the
[Compose runbook](../../deploy/compose/README.md#accounts-the-page-people-and-the-commands).

Every account takes one seat, also one that is turned off or was never used.
Deleting an account is the only thing that frees its seat.

| | Turn off | Delete |
| --- | --- | --- |
| Can be undone | Yes, at any time | No |
| Seat | Stays taken | Free |
| Files, chats and memory | Kept | Deleted, except what others still use |
| When | The person is away, or you are not sure | The person has left and nobody needs their files |

You can't turn off or delete your own account, nor that of the last
administrator who can sign in.

## Administrators

Have at least two, so that one can help when the other can't sign in. If you are
alone in the role, your own Details remind you.

Open somebody's Details and press **Make administrator**. The button is there once
the person has signed in, while their account is on and no link waits for them. They can use **People** right
away, without signing in again. **No longer an administrator** ends the role just as
fast. Chats, files and synths stay with the person, and so does work in progress,
except a large job, which stops. If you have a password, you are asked for it both
times. Your own role is for another administrator to change, and the last
administrator always stays one.

The line in Details depends on who gave the role:

| In Details | Meaning | Who can end it |
| --- | --- | --- |
| "made by", a name and a date | An administrator or the provider pressed the button or ran the command | Any other administrator |
| "since the start" | The person set up the installation, or had the role before sources were recorded | Any other administrator |
| "set by" the provider | The address is on a list in the settings of the server | Whoever runs the server |
| The provider decides | The company account carries the role | Whoever looks after the company accounts |

The list matters only with the company account, each time a person signs in. A new
entry gives the role then, and a removed one ends it. Two groups keep it all the
same: people whom an administrator has also given the role, and the last
administrator. If the settings have no list any more, its administrators stay, read
"since the start", and can be changed on this page.

Whoever runs the server can also hold somebody at a lower role. Details then show
the reason instead of the button.

## Add a person

How somebody gets an account depends on how people sign in here.

**With the company account.** The account is made when the person first signs in,
so there is nothing to add. The page has a message with the address that you can
send to a new person yourself.

**With a password.** Choose **Add a person** and type the email address and, if
you like, a name. You get a message with a link, and send it yourself: HartMesh
sends no email. The person opens the link and chooses a password. You never see
that password. A person with a password can later set or clear their name under
**Settings → Account**; other names are corrected on this page.

## Links

Links exist only for accounts with a password. A link:

- works for seven days, and the page names the last one;
- is used up when a password is chosen with it. Opening it changes nothing;
- is shown once. HartMesh keeps no copy that could be shown again;
- stops working when a newer one is made for the same person, and when their
  account is turned off or deleted.

Whoever has the link gets into the account, so send it only to the person it is
for. If it is lost or reached somebody else, make another.

**New link** is for somebody who forgot their password. At once:

- the old password stops working, before the new one is chosen;
- the person is signed out everywhere, and their access tokens end for good;
- schedules, chat apps and connections go on.

For another administrator's account you are asked for your own password, if you
have one. You can't make a link for yourself, nor for an account that is turned
off: turn it on first.

### What the person sees

- Someone signed out by a new link reads on the sign-in page that a new link was
  made and that they need it.
- After a password was chosen with a new link, the person is told once: when, and
  who made the link. The first link of an account is not news. Somebody who
  did not do this themselves should tell an administrator and ask for another link.
- **Settings → Account → What administrators can do** says to everybody what
  administrators can't open. For an account with a password it also lists the links
  of the last 90 days, also those made by whoever runs the server.

## Turn an account off

**Turn off account** signs the person out everywhere and keeps them out. From
that moment nothing new starts for them: no session, access token, schedule or
chat app. You can close the page; the server goes on by itself.

**What stops.** Replies being written, large jobs, long tool tasks and
everything that was waiting to run. This usually takes seconds. While it lasts
the page says that the work is being stopped.
After two minutes it says instead that some work may still be running, and offers
**Try again** where that can help. Where it can't, the rest ends by itself,
usually within about an hour. What was already done elsewhere, such as an email
that was sent, stays done.

**What is held for them:**

- schedules;
- chat apps, including Telegram bots;
- the choice which synths may use the person's own connections.

**What is kept.** Files, chats, memory, private synths and connections. Nobody
can use them meanwhile, and the seat stays taken. To free the seat, delete the
account afterwards.

**Shared synths.** They have no owner from now on and keep working for the
people they are shared with. The page says how many need a new one; **Choose**
takes you to them.

**What the person sees.** The sign-in page says that access is turned off and to
ask an administrator. A page that was open goes there.

If the person has left the company, close their company account at the sign-in
provider too. Turning off the account here does not do that.

## Turn an account on again

**Turn on again** gives back what was held. After signing in, the person reads
once which things work again.

| Comes back | Does not come back |
| --- | --- |
| Schedules, from their next time on | Times that passed meanwhile. A one-time schedule whose time has passed stays paused |
| Chat apps and Telegram bots | Messages sent to a bot meanwhile. Send them again |
| Which synths may use the person's connections, where they may still use the synth | Access tokens. Make new ones |
| Private synths, chats and files | Work that was ended. Start it again |
| Shared synths that nobody else was given | Shared synths that have a new owner. The person can still use them |

The person signs in again: open sessions do not come back. Somebody who still had
a link to choose a password needs a new one; a one-time password from whoever runs
the server goes on working. A limit that whoever runs the server set
on the person's role stays.

## Delete an account

Deleting is final. **There is no way to get anything back**, so save the files
somebody still needs first.

An account has to be turned off before it can be deleted. Two kinds can be
deleted at once: one that nobody ever signed in to, as long as it has no chat or
file, and one that can't sign in here any more. For these the page offers only
**Delete account**, not **Turn off account**. HartMesh is only sure that nobody
ever signed in for accounts made since this page exists; turn an older one off
first.

**At once.** The seat and the address are free, and nobody can read the person's
things any more.

**Afterwards.** The server removes what is left, usually within minutes; thousands
of chats take longer. It goes on after a restart, and nobody has to wait for it.
If something can't be removed, whoever runs the server sees that it is not finished.

| Deleted | Stays |
| --- | --- |
| The person's chats and files | Conversations somebody else is still in, with the person's messages |
| Private synths with their files and memory | Shared synths with their files, memory and tasks, without an owner until you choose one |
| What was remembered about the person | Files the person shared with everyone |
| Schedules, access tokens, chat apps and bots | The company's connections, also those the person made |
| The person's own connections. Each service that allows it is asked to end the access | The record of what administrators did |
| The name and address of an account with a password | The name and address of a company account, for the list of deleted ones |

A conversation from before there were accounts may have no recorded owner. If
somebody else also has something in it, or that can't be told, all of it stays.
Whoever runs the server sees which conversations these are.

A few places are outside its reach: backups, which keep the state of their day;
files people sent through WeChat, because nothing there says who sent them; other
services that got something from HartMesh, such as a mailbox, or a memory service
that can't delete; the bot itself in the person's Telegram account; and data that an
added extension keeps for itself.

With passwords, the same address can be added again. That makes a new, empty
account.

## Let somebody in again

With the company account, somebody whose account was deleted stays out, even
though the sign-in provider still knows them. They are listed under **Deleted**
with their name and address, which are kept for this.
**Let in again** allows them to sign in. They start with a new, empty account
that takes a seat and has their name; nothing else of the old one returns. If they were an
administrator, only the company's sign-in can bring that back by itself. It is refused while no seat is
free or while another account has their address.
