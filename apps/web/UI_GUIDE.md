# Building screens with the shared interface kit

Every screen, in the core and in modules, uses one stylesheet (`apps/web/styles.css`) and one kit (`apps/web/js/ui.js`). Import from them and do not copy them: a module needs no CSS and no helpers of its own. Everything is served from the ERP itself, so screens also work without internet. Do not load fonts, scripts or images from other sites.

## A module in one file

`packages/modules/<id>/static/ui.js`:

```js
import { badge, button, card, date, figures, html, money, openForm, screens, table } from "/js/ui.js";

const BASE = "/api/v1/hrms";

async function employeesTab(view) {
  const { employees } = await view.get("/employees");
  view.show(html`
    ${figures([["People", employees.length], ["Salaries this month", money(120000), "3 not paid yet", true]])}
    ${card("Employees", table([
      ["Name", (e) => button(e.name, "open", { id: e.id })],
      ["Joined", (e) => date(e.joined_on)],
      ["Salary", (e) => money(e.salary), "num"],
      ["Status", (e) => badge(e.status)],
      ["", (e) => button("Edit", "edit", { id: e.id }), "do"],
    ], employees, { empty: "No one added yet.", search: "Find a person", export: "Employees" }),
    { actions: button("Add employee", "create", {}, "primary") })}`);
  view.actions = {
    open: ({ id }) => view.go(employeeScreen, id),
    create: () => openForm({
      title: "Add employee",
      fields: [{ name: "name", label: "Name", required: true }, { name: "joined_on", label: "Joined on", type: "date" }],
      onSubmit: (data) => view.post("/employees", data).then(view.reload),
    }),
  };
}

export const render = screens({ base: BASE, tabs: [["employees", "Employees", employeesTab], ["payroll", "Payroll", payrollTab]] });
```

For a single screen without tabs, use `screens({ base: BASE, screen: myScreen })`. When a module has two nav items, `ctx.module.id` tells `render` which one was opened (see `manufacturing/static/ui.js`).

## The `view` a screen receives

| Member | Use |
|---|---|
| `get(path)`, `post(path, body)`, `put(path, body)` | Call the API under `base`. A failure shows its message to the person. |
| `api(fullPath, options)` | Call another module's API. |
| `maybe(path)` | Like `get`, but `null` when it is not allowed or fails. For extras a screen can do without. |
| `show(html)` | Draw the screen. |
| `actions` | What each `button(label, action, data)` runs. An error is shown as a message. |
| `reload()`, `go(screen, args)`, `jump(tabId, screen, args)` | Draw again, open a detail screen, open a screen under another tab. |
| `navigate("#/sales/orders?q=SO-2026-0001")` | Go to another area. `?q=` fills the table search and `?do=create` runs that action. |
| `patch(path, body)` | Change a record. `changed(fields, record, data)` gives only what the person changed. |
| `query` | What the address carries after `?`, such as `side` and `id` in `#/module/reports/statements?side=customer&id=…`. |
| `toast(text)`, `toast(text, "error")` | A short message. |

`can("hrms.write")` from `/js/api.js` says whether to show a button. The server must still check.

## Pieces

- **Text and figures**: `html`, `icon(name)`, `money` (₹1,234.00), `rupees` (₹1,234), `rupeesShort` (₹1.2 L), `qty`, `date`, `dateTime`, `dueNote` ("3 days late"), `today`, `sentence`.
- **Layout**: `card(title, body, { actions, note })`, `figures([[label, value, note, isBad]])`, `facts([[label, value]])` for one record's details, `statement([[label, amount, "total"]])`, `empty(text, button)`, `badge(status, label)`.
- **Tables**: column kinds are `"num"` (right aligned) and `"do"` (the row's buttons). On a phone each row becomes a card by itself. A table shows its first 100 rows with a "Show all" button; search and the Excel file cover every row.
- **Charts**: `columnChart([{ label, value }])`, `barChart([{ label, value, late }])`, `meter(value, max, isLow)`.
- **Forms**: `openForm`. Field types are `text`, `number`, `date`, `select`, `checkbox`, `textarea`, `file` (with `accept`), and other HTML input types. `{ heading: "…" }` splits a long form. Also `help`, `wide`, `placeholder`, `pattern` with `patternHelp`, and `rows` for repeating lines. `live(data)` shows a running total and `onChange(name, scope)` fills in fields.
- **Before something hard to undo**: `confirmAction(title, note, button, run)`.
- **Printing**: `printLink(doc, id, label)` for saved records that `/print.html` knows, `openSheet(html)` for anything else.
- **Notes and files of a record**: `notesLink("sales_order", id)` shows the button when Documents is switched on. A module adds its own kinds with `services["dms"].register_record_type(...)`.
- **India**: `/js/india.js` has the states, GST rates, GSTIN pattern and `whatsApp(phone, text)`, a link with the message ready to send.

`badge` knows the usual statuses. Add a new one to `TONES` in `ui.js` when it should not be blue.

Icon names for the manifest are in `apps/web/js/icons.js`. An unknown name shows a dot.

## Rules

1. Build markup only with `` html`…` ``. It escapes every value. Never join API text into markup by hand.
2. Use colours from the variables in `styles.css` (`var(--text)`, `var(--muted)`, `var(--accent)`…), never fixed ones, so the dark theme works.
3. Write as the owner speaks: "Customers owe you", not "Accounts receivable". Say what a button does: "Record payment", not "Submit".
4. One primary button per screen. An empty table says what to do next.
5. Show dates with `date` and amounts with `money`, never as the API sends them.
6. Check each screen at 390 pixels wide and in the dark theme.

## The first page

`#landing` in `index.html` is what people see at the plain address before signing in. `/#sign-in`, or a link to a page inside, opens the sign-in card. Its styles start with `.land-`. Photos are in `apps/web/img/`; each is CC BY 2.0, so a new or changed photo needs its line under "Photo credits" and must show no company's name or logo. Claim only what the app does, and never invent customers or figures.
