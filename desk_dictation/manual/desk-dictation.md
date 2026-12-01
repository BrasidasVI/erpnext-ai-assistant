---
title: "AI Assistant help: dictate, My Tasks, build estimate, quotes, photos, PDF"
description: "How to use the AI Assistant: dictation, My Tasks, Build estimate, Review Quote, photos and PDFs. This app is not part of ERPNext, so ERPNext's manual does not mention it."
---

## Dictate or type

1. Tap the round microphone button. Drag it to move it.
2. Tap **Record** and speak, or type. Recording stops after a minute of silence, or when you tap **Stop**.
3. Check the text, then tap **Send**. Nothing is sent before that.

If there is no connection, the recording stays on this device until it is transcribed. Tap **Try again**.

Say who and what: "Quote for Jordan Lee, twenty deck boards". If a record is open, "this" means that record.

## Choose the AI model

Tap the model name at the bottom of the AI Assistant box. A stronger model or higher effort is slower and uses more of the
plan. It applies to what you send next. My Tasks shows the model used under **Recently done**. "AI worker is not running"
means requests wait until it is started.
With Codex, the picker shows the models offered by the signed-in runner and the efforts supported by the selected model.
If your saved effort is unavailable for that model, the picker uses the model's default effort.
On the local Ubuntu server, the ERPNext containers start again after a reboot if they were running before shutdown.

## My Tasks

Tap **My Tasks** in the AI Assistant box. It opens as a card over the page you are on; tap **Close**, tap the
dimmed page, pull the card down or go back to return. Signing in opens My Tasks as a page. It lists questions to answer, rooms and quotes to review, finished
work, PDFs and answers, and anything that did not work. **Try again** repeats a task that failed.

## Leads and quotes

1. Dictate the lead or quote. A draft appears in **My Tasks** under **Ready to review**.
2. Tap **Review**. Correct anything. Prices come from the price list; the assistant never makes them up.
3. To change it by voice, open the AI Assistant box on that page and say the change. **Undo** reverses it.
4. Tap **Confirm**. Only now are the Lead and the draft Quotation made. The Quotation is not submitted or sent.

An address is saved with the lead or client when it has a street and a city. If the client already has a
different address, the new one is added as the shipping address. Without a city it is kept as a comment.

Lines without a price are looked up: saved prices first, then the web. **Looking up prices** shows while it runs. Each found
price shows the store, the product, when it was found and whether it came from the store's page or a search result.
They are material costs: what the store charges. You decide what the client pays: **Use at cost** or **Add markup**, for one
line or all, or say "use the prices you found". Nothing is used by itself, and the cost stays shown beside the price you
chose. You can also say "look up prices at Home Depot". The usual markup is set in **Assistant Settings**. They are kept
under **Setup > Found Prices** with their date and link, and are used again for 30 days.

**Not priced** lists lines without a price, because the client would see 0.00. Go back and add the price, or
go ahead anyway. The same check comes up when the Quotation is submitted and when a PDF is made from a draft.

To change a draft Quotation that already exists, or find its prices, say so: "find prices for the Morgan Hill quotation". It
opens for review, and **Confirm** updates that Quotation. A submitted one cannot be changed here.

Under **Recently done**, **Details** shows what was searched for a price, what came back and why it was or was not used.

Each material line ends with what it is for, such as "2x10x8 pressure-treated lumber - stair stringers".

## Change a record

Say it: "change the phone number on Lakeside Cabins", "make that quote good until January 31", "add a note on this client",
"add a to-do to call Morgan Hill on Friday". Small changes are made at once. They are listed under **Changes to check** with
what it was and what it is now. **Check** opens the record with the changed fields outlined and a bar with **Undo**, **Next** and
**Done**. Undo puts the old values back and keeps anything changed since.

Some changes wait under **Changes waiting for you** until you tap **Apply**: new records, invoices, orders and prices, a number
you did not say, removing a row, more than five records, anything that came from a file, and records whose saving sends a
message. Submitting, cancelling, deleting, sending and payments are never done by the assistant: it finds the record, and
you tap **Open** and do it there. Submitted records, users, permissions, passwords and the system's setup cannot be changed.

Under **Changes Made** in the menu is every change. Under **Changes not made** is why one was refused.

## Memory and saved instructions

Say "remember that I always put demolition first", or "save this as how I write a quotation: ...". Both are plain records
under **Setup > Memory** and **Setup > Instructions**. You can edit, disable or delete them there, or say "forget that".
Memory goes with every request. An instruction is read when it applies.

## Files

Tap **Attach** to send a PDF, Word, Excel, CSV or text file with a request: "make an estimate from this list". Scanned pages
are read too, up to ten per file. Prices in a file are never put on a quote. Text of files attached to records can be
searched: "what does the spec say about the soffit?". Only files you may open are used. Pictures are not searched.

## Build estimate

On the ERPNext desktop, click **Room Checklists**, choose a room type and click **Open checklist**.
Each topic has its own editable field on the room form.

1. Tap **Build estimate** in the AI Assistant box and choose a room.
2. Tap **Open room form** to fill in all the topics on one page. Pick from a dropdown where choices are available,
   or type your own answer. Drafts save as you go and reopen under **My Tasks → Rooms to review**.
3. Use **Dictate answers** to open the AI Assistant for that room. Tap **Record**, check the text and tap **Send**
   to fill fields on the same form. You can also send a dictation straight from **Build estimate** to start a room.
4. Check the answers and tap **Confirm room** to add it to a new or open estimate.
5. Use **Add a room** for the next one. **Edit topics** changes a room's topics.

To change a dropdown, open its **Room Question** record and put one option per line in **Choices**.

## Photos

- **With a dictation:** tap **Attach** next to **Record**, take or choose photos, then **Send**. They join the room or draft
  that the dictation makes. With no connection they stay on this device until they upload.
- **While reviewing:** tap **Add photos** on the room or quote.
- **On a saved record:** open the Lead, Opportunity, Customer, Quotation or Project and tap **Add photos**.

On **Confirm** the photos are attached to the Lead or client and to the Quotation, named after their room. They are under
**Attachments**. A Lead's or Opportunity's photos also go to the Opportunity, Customer or Quotation made from it.
Photos are private and made smaller when uploaded. The assistant can look at the ones sent with a request, so they go
to the AI company. It never takes prices, quantities or measurements from them.

## Receipts

Tap **Add receipt** in My Tasks and take a photo or choose a PDF. Use one receipt at a time, with all its pages. Emailed
receipts arrive by themselves once email is set up. Under **Receipts to check**, compare the lines with the picture, correct
anything, and tap **Confirm**. A draft expense (Purchase Invoice) is made too; nothing is submitted. **Check These** lists sums that do not add up and possible copies. The prices paid are saved
under **Setup > Found Prices** and are preferred over prices from the web. The receipt shows web prices and draft quotations
that differ.

To receive them by email: make an **Email Account** with incoming mail for a mailbox used only for receipts, set
**Append To** to Store Receipt, then set **Emailed receipts belong to** in **Assistant Settings**. Forward receipts to it, for
example with a Gmail filter.

## PDFs

Say "make a PDF of the quote for Jordan Lee". The record must already exist. When it is done, tap **Open PDF** in
the AI Assistant box or in **My Tasks**.

The file is also attached to the record: open the record and look under **Attachments**. Every PDF made is in the
**File** list as well. Dictating it again after the record changes makes a new file; the old one stays.

## Questions about your data

Ask "how much have I quoted this month?", "which quotes are not sent?" or "who owes me money?". The answer shows what it
came from: buttons open the records and reports, and the time says when ERPNext was read. It only reads what you may read.
"Check these numbers" means a number was not in anything that was read.

Then ask a follow-up: "and last month?" or "make the second one a PDF". The box keeps the chat for four hours; **New chat**
starts again. In My Tasks, **Follow up** carries on an earlier answer.

## Questions about the software

Ask "how do I record a deposit?". The answer names the manual page it came from.
In **My Tasks**, choose **Follow up** to continue the conversation or **Dismiss** to clear the answer from **Recently done**.

## What is kept

Recordings are deleted once transcribed. What was said is deleted once the draft or room is confirmed or
discarded. Photos are deleted when their draft or room is discarded. The records, PDFs and answers stay.

### Field Operations

On sites that have the separate Field Operations app installed, open its dashboard in Desk to start a site visit, add rooms and save a reviewed package for estimating. The Field Operations workspace contains the checklists and package revisions.

In a field checklist, use **Add reading** beside a measurement or **Attach photograph** beside a photo prompt to link the entry to that question. Choosing **To verify** adds the question to outstanding items.

## Field Operations photo markup

On a saved room, open **Mark up** on a photograph. Draw with **Pen**, or choose **Text**, type a label and tap the photo to place it. Choose a color for each mark. **Undo** removes the latest mark. Select **Use markup**, then save the room. The original photo stays available. Selected report photos show the marks in the PDF, and JSON includes the mark coordinates and colors.
