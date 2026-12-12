1:# 🍷 Pour Decisions Agent
9:## 🧩 The problem
13:## ✨ What it does
17:- 🏛️ each step's **agency**, **form** (with a link), **where to submit it** and **turnaround time**
18:- 🔗 an **official source link for every step**
19:- 🗓️ a **timeline** of the steps in order
20:- 🔔 a **Monitor** check that flags when an official page in the plan has changed
22:## ⚙️ How it works
43:### 🔒 Official sources only, enforced in code
47:- searches are limited to `ny.gov` and `nyc.gov` sites, and any other result is dropped before Claude sees it
48:- page reads of any other site are refused
49:- any plan step whose source or form link is not official is listed under `warnings`
51:## 🚀 Run it
73:## 🔌 API
75:### `POST /chat`
97:- `{"type": "questions", "questions": ["..."]}`: show them, then call `/chat` again with the same `intake` and the questions and answers added to `messages`. At most 2 rounds of questions.
98:- `{"type": "plan", "summary": "...", "steps": [...], "warnings": [...], "monitor": {...}}`, where each step has `order`, `title`, `agency`, `form_name`, `form_url` (may be empty), `submit_to`, `turnaround` (free text, or `"not stated"`) and `source_url`.
99:- `{"type": "error", "message": "..."}`
101:### `POST /monitor`
105:### `GET /health`
109:## 📁 Project layout
121:## ⚠️ Limits
123:- **Not legal advice.** The plan points to official sources; check them, and talk to the State Liquor Authority or a licensing professional before you file.
124:- Fees, review times and forms are quoted from official pages at the time of the run and can change. Where official sources disagree (for example, older and newer guidance on when to notify the community board), the plan's summary says so.
125:- New York City only, and liquor licenses only, for now.
127:## 🔭 What's next
129:- 📬 Email or text alerts when Monitor finds a changed requirement
130:- 🚚 More licenses and permits, such as a food truck permit
131:- 🌐 Plans in the languages New York's business owners speak
133:## 🙏 Credits
Shell cwd was reset to /Users/hidefusaokabe/Documents/My Remote Vault/Technology/In-person Meetups/December 12, 2026 - Claude Community x Tavily Build Day
