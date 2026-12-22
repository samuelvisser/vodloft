# What VODLoft tells you, and where

VODLoft tells you about two different things:

- **Something that stays true until it is dealt with**, such as a disk that is almost full, a sign-in that expired, or
  a new playlist VODLoft waits for you to choose. It shows on the **Home** page under **Needs attention** for as long
  as it is true, and disappears by itself once it is fixed or answered.
- **Something that happened once**, such as a finished download or a new VODLoft version. It can be sent as a
  message: a push to your phone, a message to Discord or email, or a refresh of your media server. See
  [[Messages-and-Actions]].

The two meet: whenever something new shows up under Needs attention, it is also sent as a message to whoever asked
for it, so you hear about a problem even when VODLoft isn't open.

## How serious it is

Everything VODLoft tells you has one of four levels. The level decides where it shows by default.

| Level | What it means | Home | Messages out of the box |
| --- | --- | --- | --- |
| **Problem** | Something is broken and stays broken until someone acts: a download that keeps failing, a sign-in that expired, the disk almost full, a download disk that is read-only, downloads VODLoft cannot change because they belong to another user, a task or a media server that keeps failing, background migrations that stopped making progress (which hold up all other work until they finish), no Local Media Profile. | Under Needs attention, first | Pushed to administrators |
| **Needs you** | Nothing is broken, but VODLoft waits for a choice: a new playlist, downloads to move to another season, a video its site no longer has. | Under Needs attention | Pushed to administrators |
| **Tip** | Advice, such as collections you could group under their creator. Nothing waits for it. | Under Needs attention, last. **Later** hides it for a week, **Dismiss** for good. | Not sent |
| **News** | Something went as it should: a download, a new episode, a VODLoft update. | Never under Needs attention; the latest show in Recent activity | Only a new VODLoft version is pushed; anyone can choose more |

Administrators see everything under Needs attention. Other users see what they are allowed to see, including the
choices about collections they added themselves.

## Pop-ups while you use VODLoft

When something **you started** ends, VODLoft tells you with a pop-up in the corner of the screen:

- an action you started, such as a sync, a file rename or writing metadata, finished, partly finished, failed, or
  was stopped by VODLoft (stopping it yourself shows nothing);
- your Quick download is ready to save, with a **Download** button;
- the file scans of an import you started are done, with a **Review matches** button.

These pop-ups belong to your account, not to the browser tab. If you closed the tab, or start VODLoft on another
device, you still see them there once, for up to a week. Once one page has shown a pop-up, no other page shows it
again.

Short confirmations of what you just clicked, such as "Saved", only show on the page where you clicked.

## Choosing what reaches you

- **Settings › Messages and actions** holds the rules for everyone. Out of the box: *when any problem happens, push it
  to administrators*, *when VODLoft needs a choice, push it to administrators*, and *when a VODLoft update is out,
  push it to administrators*. A daily summary is one switch away.
- **Account › Notifications** is your own page. You can choose anything you are allowed to see, such as any problem,
  or the choices about collections you added.

A rule can also send something again **every day while it stays open** on Home, so a problem nobody fixed doesn't get
forgotten. This is off by default; switch it on in the rule.

How to set up rules, destinations and push messages is explained in [[Messages-and-Actions]].
