# Ceramic Glaze Analyzer — User Guide

For a new user. Read Part 1 first. It takes about half an hour and gives you a
working recipe. Parts 2 and later are reference: open the part you need when
you need it.

The program is a desktop app for one potter or one small studio. You keep your
recipes, your material stock, your firings and your tests in one place, on
your own computer. It does not use the internet.

---

## Contents

**Part 1 — Getting started**

1\. What the program does

2\. Install and first start

3\. The window at a glance

4\. Your first recipe, step by step

**Part 2 — The recipe**

5\. The recipe editor

6\. Reading the Chemistry tab

7\. Weighing out a batch

8\. Specific gravity and buckets

**Part 3 — Stock and shopping**

9\. Inventory

10\. Suppliers, reorder points and the buy list

11\. Shopping list and cost

**Part 4 — Firings and results**

12\. Firing history

13\. Kiln log and kiln loads

14\. Hazards and safety

**Part 5 — Finding and comparing**

15\. The recipe list, search and tags

16\. Recipe Log, Compare Recipes, Variants, Glaze Lookbook

17\. Projects

18\. Recipe history and undo

**Part 6 — Testing and design tools**

19\. Line blends and triaxial blends

20\. Physical tests and test curves

21\. Glaze limits

22\. Solve from a target formula

23\. Substitute a material

24\. Prediction vs outcome, and the defect guide

25\. Cone and temperature

**Part 7 — Materials**

26\. Materials Database

27\. Materials Audit

28\. Clay bodies

**Part 8 — Getting data in and out**

29\. Printable sheets, cards and books

30\. Moving recipes to and from Glazy

31\. Import a recipe from text or a file

32\. Library archive

**Part 9 — Protecting your work**

33\. Check my library

34\. Backups

35\. Verify and restore

36\. Moving to a new computer

**Part 10 — Reference**

37\. Preferences

38\. Keyboard shortcuts

39\. Troubleshooting

40\. Words used in this guide

41\. What the numbers can and cannot tell you

---
# Part 1 — Getting started

## 1. What the program does

You type a glaze recipe as percentages. The program tells you:

- the **chemistry** of that recipe, as a unity formula (UMF), a silica-to-alumina
  ratio, an estimated coefficient of expansion (COE) and an estimated cone;
- whether the recipe is **short of any material** in your stock;
- how the recipe **behaved in real firings** that you recorded;
- whether a **glaze fits a clay body** you also keep in the program.

You can print a bench sheet to weigh from, a bucket label, a recipe card, or a
shopping list. You can move a recipe to and from [Glazy](https://glazy.org), the
public recipe site.

What it does not do:

- It does not fire a test for you. Every chemistry number is an **estimate**
  from the oxide analyses in your material records. The fired result is the
  only proof.
- It does not add water, mix, or measure. It only does the arithmetic and keeps
  the record.

Rule of thumb: use the numbers to choose what to test. Use the kiln to decide.

## 2. Install and first start

There is a ready-made copy. You do not install Python.

1. Copy the whole folder `GlazeAnalyzer` (the one with `GlazeAnalyzer.exe`
   inside) to a place you can find, for example `Documents\GlazeAnalyzer`.
   Copy the **whole folder**, not just the `.exe`. The folder holds the program
   files and your data.
2. Double-click `GlazeAnalyzer.exe`.
   If the person who set this up made a desktop shortcut called
   **Glaze Analyzer**, use that.
3. The first start creates your database in `data\glaze_analyzer.db` next to
   the program. It also fills it with about 89 common studio materials, each
   with an oxide analysis.
4. Windows may warn about an unknown publisher. Choose **More info → Run
   anyway**. The program is not signed.

To work on a different computer, copy the whole folder. Your data travels with
it. See Part 9 for a safer way to move or back up.

If you run it from the source code instead (`python main.py`), that is for
development. This guide describes the app, and the two run the same way.

## 3. The window at a glance

The window has three columns.

**Left column — your recipes.**
- **Search name or tag…** box at the top.
- The project filter under it (All recipes, Unfiled, or one project).
- The list of saved recipes.
- Buttons: **New recipe**, **Duplicate**, **Delete**.
- **Line Blend…** and **Triaxial Blend…** buttons.
- **Inventory…** button, which opens the stock window.
- **Save recipe** button at the bottom of this column.

**Middle column — the recipe editor.**
Name, cone, unit (Percent or Grams), batch weight, specific gravity and
from-volume buttons, tags, notes, and the material tables. Details in Part 2.

**Right column — tabs.**
Twelve tabs, in this order:

| Tab | What it is for |
| --- | --- |
| Chemistry | The numbers for the open recipe |
| Inventory & Shopping List | What this batch needs against your stock |
| Materials Database | Every material, with add, edit and delete |
| Materials Audit | Materials whose analysis cannot be trusted |
| Clay Bodies | Your clay bodies, for the fit check |
| Glaze Buckets | The buckets of mixed glaze you have |
| Firing History | Every firing of the open recipe |
| Kiln Log | Every firing in the library |
| Recipe Log | Every saved recipe, as a table |
| Compare Recipes | Two or three recipes side by side |
| Variants | One recipe and its whole family |
| Glaze Lookbook | Search glazes, filter by surface, defect, firing date and project, see firing details, recipes and photos, manage uploads and the main photo, and open a glaze in the editor |

The window remembers which tab you used last, and, if the preference is on,
which recipe you had open.

The **status bar** at the bottom shows short messages: saved, exported, how
many materials are low, how old your newest backup is. Read it. It is where the
program tells you what just happened.

On a short screen, such as a laptop at 768 pixels, the window stops at the
screen edge instead of running under the task bar. The tabs and the editor then
get a scroll bar down the side. Scroll to reach the part you cannot see. The
status bar stays at the bottom of the window.

**Menus.** The bar across the top has four menus: **File** for backups, exports
and imports, **Edit** for undo, search and preferences, **Tools** for the extra
tools, and **Help**.

**Help → User Guide** opens this guide: the PDF that sits beside the program, or
`USER_GUIDE.md` when you run the program from source.

**Help → About** shows the version of this copy and the folder that holds your
data. Look there when you want to back up or move the program.

## 4. Your first recipe, step by step

We will make a simple cone 6 clear and look at its chemistry.

1. Click **New recipe**. The editor clears.
2. In **Name**, type `Cone 6 Clear`.
3. In **Cone**, type `cone 6`. This field is free text. `6`, `cone 6` and
   `Cone 6 reduction` are all accepted.
4. Leave the unit on **Percent**. A new recipe starts at a 1000 g batch weight.
5. In the **Glaze Materials** table, click the first row's material box and type
   `custer`. Pick **Custer Feldspar** from the list. Type `35` in the amount.
6. Press Tab or click the next row's material box. Type `silica`, pick
   **Silica**, amount `25`.
7. Next row: `whiting`, **Whiting**, amount `20`.
8. Next row: `epk`, **EPK Kaolin**, amount `20`.
9. Watch the **Chemistry** tab on the right while you type. It fills in as you
   go. With these four rows the base total is 100%.
10. Look at the **Weight (g)** column. At a 1000 g batch, Custer Feldspar shows
    350 g, Silica 250 g, and so on. That is what you weigh.
11. Click **Save recipe**. The recipe appears in the left list.

Now add a colorant:

12. In the **Colorants** table, add **Cobalt Oxide** with amount `1`.
13. The base stays at 100%. Colorants sit on top, the way they do on a recipe
    card. The batch weight still refers to the base.
14. Click **Save recipe** again.

Two things to try next:

- **Inventory & Shopping List** tab: it now says what this batch needs and how
  much you have. If you have not entered stock yet, every row shows as short.
  Part 3 fixes that.
- **File → Print bucket label…** if you want to see the printing. Part 8 covers
  all the exports.

That is the whole loop: type, read, weigh, record. The rest of the guide adds
detail and the other tabs.

---

# Part 2 — The recipe

## 5. The recipe editor

**Name.** Free text. Make it unique enough to find later: "Cone 6 Clear" and
"Cone 6 Clear (Jane's)" are two different recipes.

**Cone.** Free text, because real recipes say `6`, `cone 6`, `9-10`,
`Cone 10 reduction`. It is used for labels, sheets and filtering. It does not
change any calculation.

**Unit: Percent or Grams.**
- **Percent** is the normal glaze recipe: the base rows add to 100 and you pick
  a batch weight to weigh from.
- **Grams** is a fixed batch: each row is an absolute weight, usually because
  the recipe is written that way or because it is a small test. The batch-weight
  field is disabled in this mode.

You can change the unit of a saved recipe. The program converts and keeps the
proportions. Check the result once after such a change.

**Batch weight.** Type a number and pick g, kg, lb or oz. The **Weight (g)**
column on both tables then shows what to weigh. Colorants scale off the base
100, not off the combined total, which matches how recipes are written.

**Dry material SG.** Optional. Leave it blank to use the average 2.5. Enter a
number from 1.5 to 4.0 to store the dry-material SG on this recipe. The bench
sheet and bench mode use it for their **Water to add** estimate, and the bucket
window uses it for the top-up hint.

**Specific gravity button** (next to the batch weight). See section 8.

**From volume…** (next to the batch weight) sets the batch weight from a
finished glaze volume. See section 7.

**Tags.** Free text, comma separated: `matte, food safe, customer name`. Tags
are used by the search box and the Tag manager. They are lower-cased on save.

**Notes.** Anything you want to remember: where the recipe came from, what to
change next, a firing comment. Notes print on the bench sheet.

**The two tables.**
- **Glaze Materials** — the base recipe.
- **Colorants** — additions on top of the base. They do not count toward 100%.

Each row has a material box with search, an amount, and a weight column. Type a
few letters and pick from the list. If a material is not there, the box offers
**Add new material…** so you can create it without leaving the recipe.

**Save recipe.** Nothing is written until you press it. If you try to switch
recipes with unsaved changes, the program asks first. If the program closes
unexpectedly, it offers to recover the last unsaved draft at the next start.
If you choose **Don't save** when you close the window, the program drops the
draft and does not offer it again.

**Duplicate** copies the recipe and nothing else: no firing history, no photos.
The copy gets a name ending in `(copy)`. It keeps the recipe's dry-material SG.

**Delete** asks first, and removes the recipe's firing tests, revisions and
attached photos with it. Its whole photo folder goes, including Lookbook
uploads.

**Undo and Redo** in the Edit menu cover edits inside the editor, not saves.
For bulk work there is **Edit → Undo bulk change…**, which covers material
merges, material imports, bulk tag changes and phone imports. It lists recent
operations and rolls back the one you pick.

## 6. Reading the Chemistry tab

The tab has two halves: a list of oxide values on the left, and detail tabs on
the right (**Summary**, **Boron Chart**, **Warnings**).

**UMF (unity formula).** The recipe recalculated so the fluxes total 1.0. This
is the standard way to compare glazes. A row of numbers looks like
`SiO2 3.2, Al2O3 0.35, CaO 0.6 …`.

**Si:Al ratio.** Silica divided by alumina. Rough zones for cone 6-10 glazes:
below 3 is stiff and matte-leaning, 3 to 5 is the common glossy range, above 8
is very fluid or under-fired in look. Treat it as one clue, not a rule.

**COE (coefficient of expansion).** An **estimate** from the oxide analysis,
using the English & Turner factors. It is used to compare a glaze with a clay
body. It is not a measured expansion and it is not comparable to a dilatometer
reading.

**Estimated cone.** From the flux content. It says where the recipe is likely
to melt, not what your kiln did.

**Stull chart.** Silica against alumina, with the classic zones drawn: glossy,
matte, satin and the "highest gloss" line. Useful to see quickly where a recipe
sits and which way to move it.

**Durability triangle.** Flux, alumina and silica on a three-way plot, with the
safe zone for food-contact use shaded. Outside the zone the program says which
way the recipe is weak.

**Stull Chart** and **Durability Triangle** tabs. The same two charts for the
open recipe, at full size, with the recipe name, legend, caption and notes.
They follow the recipe as you edit it.

**Boron Chart tab.** Boron against the target for the recipe's cone, after the
Katz / Ceramic Materials Workshop approach. Useful for mid-range glazes where
boron does most of the fluxing.

**Warnings tab.** Plain-language notes: missing analysis, an untrusted material,
a value that looks impossible, a colorant with no oxide data.

**Limits…** button. Checks the recipe against a saved set of low/high oxide
ranges. See section 21.

**Compare to clay body.** Pick one of your clay bodies and the panel shows the
COE difference, the direction (crazing or shivering) and a low, moderate or
high risk. This is the standard physics: glaze expands more than the body and
the glaze crazes; it expands less and the glaze shivers. It compares two
estimates, so treat it as a warning light.

## 7. Weighing out a batch

Three ways, depending on where you are:

1. **The editor's Weight (g) column.** Set the batch weight and read the grams.
   This is the everyday way.
2. **Tools → Bench mode…** A large, high-contrast weigh-out view for standing at
   the scale. It has a tick-off for each material, **Next unweighed** to jump to
   the next one, and **Reset** for the next batch. It is a separate window, so
   you can leave it open on a second screen. If a hazard material is in the
   recipe, bench mode shows an amber block at the top. If the recipe has several
   buckets with a target or recorded SG, it asks which one you are weighing
   for. Each choice shows the bucket's target or recorded SG. If none has
   one, it skips the question and uses 1.45.
   When a bucket's target or recorded SG sets the estimate, the window shows
   that bucket's mix date and batch under the heading, with the SG value and
   whether it is the bucket's target SG or recorded SG.
   A **Water to add** line below the dry materials estimates the water for the
   batch at SG 1.45, or at the current bucket's target SG when one is set
   (otherwise the bucket's recorded SG). It uses the recipe's saved
   dry-material SG when there is one, otherwise an average of 2.5. It is not
   ticked off in the progress. If the target SG is at or above the
   dry-material SG, the window shows the limit note from the bucket window
   instead of the Water to add line.
3. **The bench sheet printed from File → Export recipe sheet…** A paper list
   with the same numbers, plus tags, notes and the firing history. It also
   lists **Water to add** after the materials, using the bucket's target SG when
   one is set, otherwise its recorded SG, otherwise 1.45, and the recipe's
   saved dry-material SG when there is one (otherwise an average of 2.5). If
   the target SG is at or above the dry-material SG, the sheet shows the same
   limit note instead of the Water to add row. Treat it as a starting estimate
   and confirm with a weighed sample.

**Subtract this batch from inventory** (Inventory & Shopping List tab). When you
have actually mixed, this button takes the grams out of stock and writes a stock
history entry. It asks before it writes. Use it so the stock figures stay true.

**Scale batch to stock…** works the other way: it sets the batch weight so the
material you are shortest of is used up. Good for "I have 400 g of frit left,
how big a batch can I make?"

**From volume…** (next to the batch weight) starts from the finished glaze.
Enter a volume in US pints, quarts, gallons or mL and the target SG. It shows
the dry batch weight and the water to add. Then **Set batch weight** sets the
batch weight in grams, so the Weight (g) column shows how much of each material
to weigh out. It assumes an average dry-material SG of 2.5, which you can
change on the form. Confirm with a weighed sample. The button is off in Grams
mode, where each row is already a weight.

## 8. Specific gravity and buckets

**Specific gravity button.** Two modes:

- **Measure SG**: weigh a known volume of mixed glaze and get the exact SG.
  No assumptions.
- **Water for target SG**: enter the dry batch weight and the SG you want, and
  it predicts the water to add. This one assumes an average dry-material
  density of about 2.5, which is stated on screen. Confirm with a weighed
  sample.

**Glaze Buckets tab** keeps the buckets you have mixed. One row per bucket:
recipe, date mixed, batch size, specific gravity, amount left. **+ New bucket…**
adds one. **Edit** changes it. The amount left is a plain editable field,
because you adjust it after a glaze session. If a bucket's estimate target SG
(its target SG, else its recorded SG, else 1.45) is at or above the recipe's
dry-material SG (or 2.5 when the recipe has none), the row says "cannot reach
target: target SG must be below the dry-material SG X" beside the recipe name.
The Recipe cell wraps the note onto more lines, so the whole note and the
other columns show together.

When a bucket has a measured SG and an amount left, the bucket window shows a
top-up line as you type. If the SG is below the target SG, it says how many
grams of dry material to add. If the SG is above, it says how many grams (and
mL) of water to add. It takes the amount left as the weight of mixed slurry in
the bucket. Each bucket keeps its own target SG, and each recipe keeps its own
dry-material SG. The window starts with that bucket's target SG, or with its
recorded SG for an old bucket that has no target SG of its own (or 1.45 when
no SG is recorded). It also
starts with the dry-material SG saved for the recipe (an average of 2.5 at
first). You can change both on the form, and they are saved when you save the
bucket.
An old bucket with no target SG of its own that you save without changing the
target SG stays without one, so the bench sheet and bench mode keep using its
recorded SG (or 1.45 when no SG is recorded). If you change the target SG, the
bucket saves it as its own
target SG. The window says when an old bucket has no target SG and uses its
recorded SG as the estimate target. If you edit the measured SG on such a
bucket, the target SG and the note follow it until you change the target SG
yourself. You can also set the recipe's dry-material
SG in the recipe editor. If the
target SG is at or above the dry-material SG, the window says so and shows no
top-up. Treat it as a starting point and confirm with a weighed sample.

After you add the dry material or water, click **Record top-up**. The window
sets the SG to the target SG, adds the added weight to the amount left,
and puts a dated line with the amount added at the end of the notes. Then
click **Save changes**. The amounts are a starting point, so check the SG
again with a weighed sample and correct the fields if the measured SG is
different.

Buckets matter in two places:
- **File → Print bucket label…** puts name, cone, batch, date mixed, SG and
  amount left on a 4x3 inch label.
- The bench sheet names the bucket when the recipe has a current one.

If a recipe has more than one bucket, printing asks which one. Each choice
shows the bucket's mix date, batch, target or recorded SG and amount left. A
bucket with no SG says that 1.45 is used. If a bucket's estimate target SG is
at or above the recipe's dry-material SG (or 2.5 when the recipe has none),
the choice also says "cannot reach target" so you can see which buckets
cannot reach it. When the recipe has no saved dry-material SG, the question
also says that the choices use an average dry-material SG of 2.5. The same
question in bench mode uses the same choices.

---

# Part 3 — Stock and shopping

## 9. Inventory

Click **Inventory…** in the left column. The window is a table of everything
you have on hand.

Columns: **Material**, **Quantity**, **Unit**, **Track reorder?**, **Reorder
threshold**, **Supplier**, and a remove button.

- **+ Add to inventory**: search a material, type the quantity and unit, add.
- **Quantity and threshold** save as soon as you change them. There is no save
  button and no draft to lose.
- **Unit**: g, kg, lb or oz. Only these four can be compared with recipe
  amounts. Another unit is flagged as "can't compare" rather than guessed.
- **Track reorder?** turns the low-stock flag on for that row. The threshold is
  the level at which you want to buy more.
- **×** removes the row. If the material is used by a saved recipe, the material
  itself cannot be deleted; only the stock row goes.
- **Receive stock…**: record a delivery. It adds to on-hand, converts into the
  row's unit, and keeps the threshold. An unknown unit is refused.
- **Stock history…** (on the Inventory & Shopping List tab, per material): every
  added and subtracted amount, with dates.
- **What isn't explained?** compares the stock history total with the current
  figure and lists anything it cannot account for, for example a manual edit.
- **Scale batch to stock…** as described in section 7.

The status bar at startup tells you how many materials are at or below their
reorder point.

## 10. Suppliers, reorder points and the buy list

**Suppliers…** opens the shop list: name and notes (phone, account number,
delivery day). **Add supplier**, **Edit**, **×**. Deleting a supplier never
deletes stock. The stock row keeps its quantity and loses only the link.

Each inventory row has a **Supplier** combo. Pick one and it saves at once. One
supplier per material: the shop you normally order that material from.

**Buy list…** answers "what do I need to order?" It lists every stock row at or
below its reorder point, with:

- on hand,
- the reorder point,
- the amount that brings it back to that point,
- the supplier.

The line at the top counts the rows that have no supplier set, so a gap is
named instead of hidden.

## 11. Shopping list and cost

**Inventory & Shopping List tab** is for the recipe you have open.

- Enter the batch weight. Each material shows needed grams against on hand.
- The status is a tick (enough), a warning (short) or a question mark (cannot
  compare: no stock record, or an unconvertible unit).
- A material with no stock record counts as zero on hand, so it shows as fully
  short. That is deliberate: silence would look like "fine".
- **Shopping list** names what to buy and how much, and shows the supplier when one is set.
- If a recipe lists the same material on two rows, the list shows one line with
the total need for that material.
- **Cost estimate** prices what it can. If a material has a cost per unit in its
  record, the needed amount is priced and added to a total. Materials it cannot
  price are named, not silently dropped.

**File → Export shopping list…** writes the same list as a printable page or as
plain text.

---

# Part 4 — Firings and results

## 12. Firing history

Open a recipe, then the **Firing History** tab. One row per firing of that
recipe, newest first.

**+ Add firing test** records:

- date fired;
- cone actually reached;
- atmosphere (oxidation, reduction, and so on);
- surface result (glossy, matte, satin, and the rest);
- defect tags (crazing, pinholing, crawling, shivering and others);
- notes;
- photos, added with **+ Add photo…** from your computer;
- which saved version of the recipe was fired, when the recipe has revisions.

**Repeat last firing** fills the form from the last test, for a re-fire.

The program blocks a pairing that has failed before and asks whether you really
mean it. That is a typo guard, not a rule.

**Advice.** Select a row and the panel shows ranked suggestions. For example,
crazing on a glaze whose COE is above the body's points at lowering expansion;
pinholing points at bisque, hold or a thinner application; crawling points at
application and bisque. Contradictory defects produce a data-entry warning
instead of a made-up fix. Every suggestion says it is a starting point.

**What changed since this firing.** When a firing is linked to a recipe
version, the panel can show the difference between that version and the current
one: amounts, added or removed materials, unit and batch. That answers "did my
change help?" without guessing.

**Link to current version** links an older test to the version now on screen.

**Hero photo.** One firing per recipe can be the hero. It is used on the recipe
card export.

**Photo gallery** under the table shows all photos across the recipe's firings,
with previous and next.

**Captions and order.** Type a caption for the photo on screen in the box under
the gallery, then press **Save caption**. **Move earlier** and **Move later**
change the order of the photos of one firing test; the buttons switch off at
the ends. The caption and the order are kept when you open the test again, and
each photo row in the firing form shows its caption after the file name.

A firing result added on the phone also comes into this tab when you import the
phone file. Section 31 covers the phone file, its photos and its delete
questions.

## 13. Kiln log and kiln loads

**Kiln Log tab** is the other view of the same data: every firing test in the
library, newest first, with the recipe named in each row. Read-only. **Open
recipe** jumps to the recipe.

**Tools → New kiln load…** (and **Edit Kiln Load**) records one firing that
holds several test recipes: the load name, date, cone, atmosphere and what was
in it. Use it when you fire a kiln full of tests and want the load recorded as
one event.

## 14. Hazards and safety

The program flags four common hazards in a recipe: **silica, lead, barium and
cobalt**. The match is on whole words, so "Cobalt Oxide" is flagged and
"Cobalt-Free Stain" is not. A lead-free claim is recognized and not flagged.

Where it shows: an amber block in bench mode, and a Safety section on the bench
sheet. Read it before you mix or spray. The flag tells you the material is
there, not how much risk it carries. Follow your own studio rules and the
supplier's safety data sheet.

---

# Part 5 — Finding and comparing

## 15. The recipe list, search and tags

- The **search box** filters the left list as you type. It matches names and
  tags.
- The **project filter** shows all recipes, unfiled recipes, or one project.
- A recipe with no firing tests shows **never fired** after its name in the list.
  Saving a firing test clears this badge at once. Deleting its last firing test
  brings it back.
- Tags are edited in the recipe editor. **Tools → Tag manager…** renames or
  deletes a tag across the library in one step, and adds or removes a tag from
  checked recipes.
- **Ctrl+F** jumps to the search box. **Ctrl+K** opens **Search everything…**,
  which searches recipes, materials and more from one box.

## 16. Recipe Log, Compare Recipes, Variants, Glaze Lookbook

**Recipe Log tab** is a table of every saved recipe with its chemistry summary
and last firing result. Sort and scroll to scan the library. **Open** loads a
recipe.

**Compare Recipes tab** lists every saved recipe with a tick box. Tick two or
three recipes to see them side by side. The page remembers the ticked recipes
and clay bodies, so they are still ticked when you open the app again. Their
glaze materials come first, one column per recipe, with the amount of each
material and a dash where a recipe does not use it. Below that: Si:Al, COE,
cone, Stull region, durability risk, boron against target, plus a Stull chart
and a durability triangle for each. A fourth tick is refused; untick one
first. Use it when you have near-identical recipes and one behaved better.
A screen reader announces each tick list and table by its own name, so recipes
and clay bodies are told apart.

Under the predicted numbers sit five rows from each recipe's last firing:
the date, the cone it reached, the clay body it was fired on, the surface
result and any defects. That puts what actually happened beside the
prediction. A firing with no defects says **None**. A firing with no body
recorded says **Not recorded**, because a defect like crazing cannot be read
without the body. A recipe with no firing shows a dash in all five rows.

The same page compares clay bodies. A clay body can link a recipe for its material mix (section 28). This table shows the figures you typed on the Clay Bodies tab: cone range, COE and notes. Tick up to three bodies in the **Clay bodies** list under the glaze table. Each body gets one column, and a dash marks a figure you left empty.

Below that, **Glaze fit on each clay body** crosses each ticked recipe with
each ticked body. A cell says **Compatible (low risk)**, a moderate or HIGH
crazing risk, or a shivering risk. It calls the same check as the clay body
picker on the Chemistry tab. Hover a cell to see both COE numbers and the
difference. A body with no COE on file says so instead of a verdict.

**Batch weight (g)** sits under the heading. It sets the batch size for the
export, 1000 g at the start. The page still shows each amount as you typed it.
The exported sheet adds the grams to weigh for that batch, for example
**40 % = 400 g**, and its subtitle names the batch. A recipe entered in grams
already gives its weight, so it is left as it is.

**Export…** at the top of the page saves every table on show as a PDF or a
printable page: glaze materials, the prediction and last firing rows, the clay
bodies and the glaze fit. The sheet also puts a Stull chart and a durability
triangle for each recipe under the tables, so a class handout shows the chart
position beside the numbers. Each chart has the recipe name above it and its
caption below. The fit cells carry both COE numbers, as they do on hover. The
file opens in print preview, so the same sheet you see can go to the bench or
to a class. The page says **Saved** and the file name when it is written.

**Variants tab** shows one recipe and every recipe descended from it: line-blend
and triaxial children, and anything you linked with **Set parent…**. Each row
shows chemistry and the last firing, so a family of tests reads as one story.

**Glaze Lookbook tab** searches and filters your saved glazes and shows their
photos.

- Type in the search box and press **Find** or Enter. It searches the glaze
  name, target cone, tags, material names, project name and firing results:
  date fired, cone fired, atmosphere, surface, defects and firing notes. Every
  word must match. Leave the box empty and press **Find** to list every glaze
  again.
- Use **Surface** and **Defect** to show glazes with a firing that has that
  surface result or defect. Both filters must match the same firing.
- Use **Fired** from and to dates to show glazes with a firing in that date
  range. Type dates as YYYY-MM-DD and press Enter or leave the box. Leave one
  box empty to filter only one end. Both end dates are included.
- Use **Project** to show glazes from all projects, **Unfiled**, or one
  project.
- **Clear filters** clears the search and all filters.
- Each glaze in the list shows the firing that matched under its name: date
  fired, surface result and defects. If you did not filter by a firing, it
  shows the latest firing. A glaze with no firing says **No firings recorded**.
- The list shows a thumbnail beside each glaze that has a photo. A glaze with
  no photo has no thumbnail.
- Select a glaze to open its recipe and its saved photos. The recipe shows the
  cone, tags, material amounts and recipe notes. The detail view shows the
  matching firing or firings, or the latest firing, with date fired, cone
  fired, atmosphere, surface result, defects and notes. The photos include
  Lookbook uploads,
  firing-test photos and the recipe photo, with no duplicates.
- **Edit recipe** opens the selected glaze in the main recipe editor. If you
  have unsaved changes in the editor, the program asks what to do first.
- Click a photo in the photo strip, or use **◀ Previous** and **Next ▶**, to
  change the large photo. The **Photo note** box under the photo changes with
  it. An uploaded photo shows the note typed at upload. A firing photo shows its
  caption. A photo with no note says **No note for this photo.**
- **Upload photo…** asks for a file first, then gives you a note box. Type a
  note and press OK to save the photo with the note. Leave the box empty and
  press OK to save it with no note. Press Cancel to cancel the upload. The
  upload accepts PNG, JPEG, GIF, BMP and WebP images. If the file is not a
  readable image, the program says so and saves nothing.
- **Edit note…** changes the note on the selected uploaded photo. Type the new
  note and press OK. Clear the box and press OK to remove the note. Press Cancel
  to keep the old note.
- **Remove photo…** asks first, then deletes the selected uploaded photo and its
  file. Press No to keep it. If another record still uses the file, such as the
  recipe photo, the file stays. If this photo is the main photo, removing it
  clears the main photo too.
- **Use as main photo** puts the selected uploaded photo on recipe cards, lists
  and exports. **Clear main photo** removes that setting; no photo file is
  deleted. The line beside the buttons says which photo is the main photo. A
  firing photo cannot be chosen here; use Firing History to pick one of those.

**Edit note…**, **Remove photo…** and **Use as main photo** work only on photos
uploaded on this page. A firing photo or recipe photo keeps its own controls in
Firing History. **Clear main photo** works whenever the glaze has a main photo.

Lookbook uploads are saved in the recipe's photo folder. Backups and library
archives keep them, with their notes, and **Photo cleanup** never removes them.

## 17. Projects

**Tools → Projects…** groups recipes into a series: a class, a product line, a
customer order. Create a project, add recipes to it, then use the project
filter in the left column to work on just that set. The window asks before it
discards unsaved changes when you switch to another project, start a new
project, or close the window.

## 18. Recipe history and undo

**File → Recipe history…** lists every saved version of the open recipe, newest
first, with what changed in each: amounts, materials added or removed, unit,
batch weight, tags, notes. **Restore** puts an old version back. A restore is a
normal save, so it is itself recorded and can be undone.

History is written only when a save actually changes the formulation. Saving
without changes does not add a version.

**Side by side.** The window compares two versions in a table: the field, the
older value and the newer value. Changed rows are marked, and the tooltip holds
the one-line summary. Pick the two versions in the **Compare … with …** lists;
the newest pair shows at once. Select a version in the list and the pickers
point at it and the save before it.

**Edit → Undo bulk change…** covers the bulk operations: material merges,
material imports, bulk tag changes and phone imports. It lists recent ones and
rolls back the one you pick. Each material import entry includes the imported
file name, for example **Import materials — glazes.csv**. If the open recipe
has unsaved edits, the program asks what to do first.

---

# Part 6 — Testing and design tools

## 19. Line blends and triaxial blends

**Line Blend…** (left column). Pick two saved recipes and a step count. The
dialog previews each step's chemistry. **Generate & Save** creates the series as
new recipes, named and noted with their parents.

Example: 5 steps between "Cone 6 Clear" and "Gerstley Heavy" gives 25/75, 50/50
and 75/25 mixes plus the ends, ready to fire.

**Triaxial Blend…** does the same in two dimensions: three recipes and a row
count produce a grid of blend points. The preview shows the chemistry and the
raw-material breakdown: how many grams of each material and how much water each
test cup needs, plus the shopping total for the whole grid. **Generate & Save**
creates every point as a recipe.

Both need Percent recipes. A ratio blend of a fixed-gram recipe has no clear
meaning, so the program refuses and says why.

## 20. Physical tests and test curves

**Tools → Physical tests…** records tests that are not a firing result: leach
tests, thermal shock cycles, dishwasher cycles, and whatever else you define.
**Add test…**, **Edit…**, **Delete**, and **Save report…** to write the table
out. Use it for the slow evidence that a glaze is food safe or durable in
service.

**Measured COE.** Choose **Measured COE** in **Add test…** for a dilatometer
reading. Enter the value in ×10⁻⁷/°C, ppm/°C (×10⁻⁶/°C) or ×10⁻⁶ in/in/°F. A
ppm/°C value is converted (×10) to ×10⁻⁷/°C for the fit check. A ×10⁻⁶ in/in/°F
value is converted (×18) to ×10⁻⁷/°C. The form, the test summary, the fit
warning and the fit table tooltip say that it was converted.

**Tools → Test curves…** plots shrinkage and absorption against cone, for a
recipe or a clay body, from your recorded tests. Use it to see a trend rather
than a single number.

## 21. Glaze limits

**Tools → Glaze limits…** (or the **Limits…** button on the Chemistry tab)
checks a recipe against a set of low/high oxide ranges: for example a limit set
for a durable cone 6 liner glaze.

- **New** makes a set, **Duplicate** copies one, **Delete** removes one.
- **Add oxide** adds a range; **Remove** takes one out.
- **Save set** stores it.
- With a set chosen, the recipe's oxides outside the range are marked.

A limit set is a checklist written by a person, often from published guidance.
It is not a guarantee. Keep the source with the set name.

## 22. Solve from a target formula

**Tools → Solve from target UMF…** builds a recipe from a target unity formula.

1. Enter the target oxides, or load a limit set's targets.
2. Pick which materials the solver may use.
3. **Solve**. The dialog shows the recipe it found and how close it gets.
4. **Save as recipe** keeps it.

The target list includes **KNaO**, the combined K2O + Na2O flux target. Use
KNaO alone, or enter K2O and Na2O separately.

The result is a starting point for testing, not a finished glaze. The solver
matches the formula; it cannot know how the glaze looks or behaves.

## 23. Substitute a material

**Tools → Substitute a material…** previews a swap: choose a material in the
recipe and a replacement. The dialog shows the chemistry before and after, so
you can see the change before you commit. **Use selected material** applies it
to the editor.

This is the fast way to answer "what happens if I use neph sy instead of
Custer?" without making a copy first.

## 24. Prediction vs outcome, and the defect guide

**Tools → Prediction vs outcome…** puts the chemistry prediction next to what
your firings recorded for the same recipe, firing by firing. Over time this
tells you how much to trust the estimates for your materials and your kiln.

**Tools → Defect guide…** lists common defects with likely causes and one check
to run for each. It is a reference, and it works from the defects you have
recorded, so it stays short.

## 25. Cone and temperature

**Tools → Cone and temperature…** converts between Orton cones, temperatures
and the common pyrometric equivalents. Use it when a supplier sheet gives a
temperature and your kiln works in cones.

---

# Part 7 — Materials

## 26. Materials Database

The **Materials Database** tab is every material in the library, searchable and
not limited to the open recipe or to stock.

Columns: name, two action buttons (**Edit** and **✕**), category, verified flag,
oxide analysis and cost. The **✕** button deletes the material. Aliases are
shown and changed in the Edit form, not in the table.

- **+ Add material…**: name, aliases, category, oxide analysis (one row per
  oxide), LOI, optional cost and source notes. **+ Add oxide row** adds a line.
  **Add to analysis** adds a compound such as a frit or a stain's declared
  breakdown. **Find analysis** searches your library and the starter list for a
  name you type; **Use this analysis** fills the oxide rows, the LOI and the
  category, and the name and notes only when they are empty. A name nothing
  matches says so and changes nothing. The form does not search the internet;
  it looks only in your library and the starter list.
- **Edit** on a row opens the same form, filled in. Edit mode also shows a
  **Verified** checkbox. Editing a seeded material keeps its verified flag and
  its usage count, so a typo fix does not demote it.
- **✕** deletes the material. It checks first whether a recipe uses the material,
  and names the recipes that do. A material used by a recipe cannot be deleted.

New hand-entered materials are saved as **unverified** until someone confirms
the analysis. To confirm one, edit it and tick **Verified**. That flag is what
the audit screen looks at.

**Tools → Import materials from a file…** brings in a list of materials from a
spreadsheet (`.xlsx` or Excel 97-2003 `.xls`) or CSV. It previews what it will
add and what it will skip. A
workbook with more than one worksheet shows a **Worksheet** picker. If no
header names a Name column, the program guesses the first column that holds
text as Name. Check the mapping before you press Import. A preview line shows
how many materials the import will create, update and skip for the current
mapping and mode. Lines below it list the names the import will create, update
and skip, so you can check exactly what will change before you press Import.
Rows that cannot be read are flagged in the same list. For rows the import
will create or update, it shows the parsed oxide values, oxide count and total
(oxides plus LOI), flags rows with no oxide analysis, and flags materials whose
oxides plus LOI do not add up to about 100%. In **Update existing** mode, the
sheet replaces the material's oxide analysis when the row has at least one
oxide value. Oxides not listed in the sheet are removed. An empty LOI cell
keeps the old LOI. When an update row keeps old values from the existing
material, a separate "Kept from existing" line shows those values. With the
leave-out option off, a row with no analysis is still imported. The bundled
list's Amount column still fills stock where no stock is tracked. In Update
existing mode, the confirmation box lists the old and new
values for each updated material. A large update set caps both the values list
and the warning list and says how many entries are hidden. It also repeats the
off-total and no-analysis warnings and affected names. An update keeps the
existing source notes when the sheet has no notes of its own.

**Leave out rows with analysis warnings** is a checkbox in the import preview.
It starts off. When you tick it, rows with no oxide analysis or an off-total
analysis are left out before Import. The preview says how many rows will be
left out, lists them under **Will leave out:** and repeats their warnings. The
summary reports **Left out N row(s) with analysis warnings.** The option is
hidden for the bundled material list, so bundled stock-only rows are not
affected. The checkbox is disabled after a successful Import.

After Import, the summary groups each unreadable spreadsheet row on one line
with all of its problems. It also repeats the no-analysis and off-total
warnings for the materials it wrote. When rows will be skipped, the preview
says that skipped rows are not checked for analysis warnings. The summary
scrolls inside a capped box when it has many lines. Buttons under the warnings
open the material editor for each warned material. After a save, the summary
warnings and buttons update. A long list scrolls inside its own box.

Each press of **Import** adds its own entry to **Edit → Undo bulk change…**.
The entry includes the imported file name, for example **Import materials —
glazes.csv**. If you import two files in one open dialog, you can undo only the
second import.

A material with no oxide analysis adds nothing to the chemistry. When a recipe
uses one, the recipe editor and the Chemistry page show an orange warning that
names the material, and the Chemistry **Warnings** tab repeats it. Each
unanalysed material in the warning has a button, for example **Add analysis
for Ball Clay**. Press the button to open the material editor for that
material. Save the oxides to clear the warning.

A second orange warning names any material whose oxide percentages plus LOI do
not add up to about 100%, such as **Half Total Frit (50%)**. The Chemistry
**Warnings** tab repeats it. Check the analysis for a typo, then save the
material to clear the warning.

**Tools → Import the bundled material list…** opens the Ceramic_materials.xlsx
file that comes with the program in the same preview. The list is optional:
nothing is added until you press Import, and the change can be undone with
**Edit → Undo bulk change…**. Names your library already has, including as
aliases, are skipped. The bundled list also maps its Amount column to stock,
for example **10 lb**. Import fills stock where no stock is tracked. Stock you
already entered is kept. The leave-out checkbox is hidden here, so bundled
stock-only rows are never left out.

**Tools → Add missing starter materials…** adds the materials the program ships
with that your library does not have. A library made by an older version keeps
the materials it started with, so this is how it gains the newer ones. The
program makes a backup copy first. It never changes a material already in the
library, including one whose analysis you edited.

**Tools → Add starter aliases to existing materials…** gives the materials you
already have the extra names the program ships with, such as **Silica 200
mesh** and **Silica 400 mesh** for Silica. A row you type with one of those
names then finds the material. Only the alias lists change, so an analysis you
edited stays as it is. The window shows what it will add, and makes a backup
copy first.

**Tools → Merge duplicate materials…** combines two records for the same real
material: the recipes that use one are pointed at the other. This is a bulk
change, so it can be undone with **Edit → Undo bulk change…**.

## 27. Materials Audit

The **Materials Audit** tab lists the materials whose oxide analysis cannot be
trusted, and which recipes each one affects: a missing oxide, a missing LOI, a
figure never confirmed against a supplier sheet, or an analysis that does not
add up.

Every row can be opened in the edit form. Fix the analysis and the recipes that
use it recalculate at once. This is the tab that makes the chemistry
trustworthy, so check it when the numbers look strange.

**Fill analyses…** fills missing or untrusted analyses from your library and
the starter list. It works offline and offers only an exact name or alias
match. A flagged material is never used as a source. A preview lists each
material, why it is flagged, its current analysis, the proposed analysis
with oxide values, LOI and total, and where the new analysis comes from.
Materials with no exact match are named and left unchanged. Nothing is saved
until you choose **Fill analyses** in the preview. The fill replaces the
oxide analysis and LOI, marks the material verified from its source, and
adds one entry to **Edit → Undo bulk change…**.

**Tools → Check my library…** puts this audit beside five other checks. See
section 33.

## 28. Clay bodies

The **Clay Bodies** tab stores your clay bodies: name, COE, firing range, linked recipe, notes.

**+ Add clay body…**, **Edit**, **×**.

**COE.** To enter a COE, tick **COE known** in the clay body form. Type the value and its unit. Use ×10⁻⁷/°C, ppm/°C (×10⁻⁶/°C) or ×10⁻⁶ in/in/°F. A ppm/°C value is converted (×10) to ×10⁻⁷/°C for fit checks. A ×10⁻⁶ in/in/°F value is converted (×18) to ×10⁻⁷/°C. The form shows the converted value before you save. The **COE (x10⁻⁷/°C)** column shows the converted value. Hover the cell, or read the glaze fit and the trial change preview, to see the conversion note. A clay body saved before this change has no unit, so it reads as ×10⁻⁷/°C.

**Recipe link.** A clay body can use a saved recipe for its material mix. Save the recipe first in the main recipe editor. Then open **+ Add clay body…** or **Edit** and pick that recipe in the **Recipe** list. The table shows the recipe name in the **Recipe** column. A dash means no recipe is linked. If you delete the recipe, the clay body stays and its Recipe link clears.

**Fabbri & Fiori diagram.** Select a clay body that has a Recipe. Under the table, the **Fabbri & Fiori diagram** shows the three-way plot of SiO2, Al2O3 and other oxides for that recipe. The left corner is 100% SiO2, the right corner is 50% Al2O3 and the top corner is 50% other oxides. The plot marks three regions: **White stoneware (Germany, England, France)**, **Red stoneware (Italy)** and **Structural ceramic (Cambodia)**. A dot shows where the clay body lands. The line under the chart lists its SiO2, Al2O3 and other oxide percentages and the region it lands in. If it lands in no named region, the line says so. Other oxides are all the remaining oxides in the recipe analysis, such as Fe2O3, TiO2, CaO, MgO, Na2O and K2O. If SiO2 is below 50%, the body is outside the diagram and the line says so. The regions are guide fields after Fabbri & Fiori (1985), with the Cambodia field after Ngun et al. (2011). A clay body with no Recipe shows a hint instead of a dot.

**Clay body analysis.** When the selected clay body lands inside the diagram, the tab shows notes on six topics: vitrification, fired colour, structural stability, strength, firing window and firing atmosphere. The notes use the oxide percentages in the recipe and the region the body lands in. They are a starting guide, not a test result. Fire test bars before you change a working body.

**Better vitrification at cone 6 and cone 10.** Two short sections suggest how to shift the oxide balance for each cone. They cover the flux share, Al2O3 and SiO2, and name common materials to add or cut. The advice follows the body's current position on the plot.

**Whiter fired body.** This section appears only when the clay body lands in the **White stoneware** field. It suggests ways to lower iron (Fe2O3) and titanium (TiO2), which colour the fired body, and to fire in oxidation.

**Clay body test log.** Use this section to record what fired test bars measured at each cone. Click **+ Add test…**, enter the cone, and fill in any values you measured: **Water absorption (%)**, **Fired shrinkage (%)**, **Density (g/cm³)**, and **Strength (MPa)**. Leave a field blank if you did not measure it. The log lists tests from coolest to hottest cone. When the clay body has a linked recipe, the line above the table shows the estimated firing range and says whether each test cone is below, in, or above that range. Low water absorption and high density, shrinkage, and strength show a mature body. To correct a test, select its row and click **Edit selected test** (or double-click the row), change the cone or readings, and click **Save changes**. Click **Cancel** to keep the old readings. To remove a test, select its row and click **Delete selected test**. A box asks **Delete the test at cone 6? This cannot be undone.** Click **Yes** to delete it, or **No** to keep it. The log is saved for that clay body and is included in backups and library archives.

**Glaze fit.** Pick a saved recipe in the **Glaze** list. The tab compares the glaze's estimated COE with the clay body's COE. If you entered a COE for the body, it uses that value. If not, it estimates the body COE from the linked recipe. The tab shows the difference, the risk of crazing or shivering, and steps to change the body mix to improve fit. It also says when a glaze change may be safer. COE values are estimates, not dilatometer readings. Confirm fit with a fired test tile.

**Trial change preview.** Under **Glaze fit**, you can test a flux or silica change before you edit a recipe. Pick a material in the **Material** list, such as a feldspar, nepheline syenite or Silica. Pick **Clay body recipe** or **Glaze recipe**. Then pick **Add**, **Remove**, or **Swap** and set the amount as a percent of the recipe. **Swap** takes the same weight out of the old material and gives it to the new one, so the recipe total stays the same. For a swap, pick the old material in the **Replace** list and the new material in the **With** list. For example, pick **Swap**, pick **Silica** or **EPK Kaolin** in **Replace**, and pick **Custer Feldspar** or **Nepheline Syenite** in **With**. When the fit advice offers a suggested change, click the **Try in preview** button above the preview. It fills the target, direction, amount, and material for you. The preview recalculates the estimated glaze COE and the estimated body COE for the trial mix. For a clay body trial, the preview also shows the SiO2, Al2O3, and other oxide shares before and after, the Fabbri & Fiori field before and after, and the estimated firing range before and after. It shows the new COE gap and the new fit risk. The preview does not change or save either recipe. If you pick **Remove** for a material that is not in the recipe, the preview says so. A body trial estimates the body COE from the recipe before and after the trial, even if you entered a body COE. A glaze trial keeps the body COE you entered. COE values are estimates. Confirm fit with a fired test tile.

Use the scroll bar on the right to reach the sections below the diagram.

The Chemistry tab's **Compare to clay body** uses this list for the
crazing/shivering check. A clay body with no COE cannot be compared; enter one
from the supplier or from your own measurement.

---

# Part 8 — Getting data in and out

## 29. Printable sheets, cards and books

All under **File**.

- **Export recipe sheet…** — a printable bench sheet as HTML or PDF, or the
  same rows as a spreadsheet (CSV). The sheet holds the cone, batch and total
  grams, each material's weigh-out, tags, notes, the firing history and the
  hazard section.
- **Export recipe book…** — every saved recipe as one PDF, one page each, for
  the studio shelf.
- **Export recipe card…** — a PNG with the recipe and its hero photo, for
  sharing.
- **Export recipe as text…** — plain text for pasting into Glazy, Insight or
  HyperGlaze. It carries the batch line and the notes.
- **Export for Glazy…** — the shorter text Glazy's import box expects. See
  section 30.
- **Print bucket label…** — the 4x3 inch label described in section 8.
- **Export shopping list…** — a printable page or plain text for the open
  recipe.

Exports go where you point the save dialog. The suggested name is the recipe
name plus today's date, in the folder that holds the database.

## 30. Moving recipes to and from Glazy

Glazy is the public recipe site at glazy.org. There is no login and no internet
connection inside this program: you copy text between the two by hand.

**Out: File → Export for Glazy…** writes:

```
Recipe: Floating Blue
Cone 6
Nepheline Syenite 47.3
Gerstley Borate 27
Silica 20.3
EPK Kaolin 5.4
+ Rutile 4
+ Cobalt Oxide 1
```

The first line is the name, then the cone, then one material per line. A `+`
marks a colorant. Paste it into Glazy's **Show Recipe Import** box.

Two things to know:
- The `Recipe:` prefix keeps a name that ends in a number ("Leach 4321") from
  being read as a material row. If Glazy shows the name wrongly, type the name
  in Glazy by hand; the materials and amounts still import.
- Glazy only knows materials in its own list. A local name such as
  "CMC (Gum Solution)" may not match there. Glazy will say which rows it could
  not read.

**In: File → Import recipe from text…** reads three things:
- text pasted from a book, a handout or a Glazy page;
- a **Glazy YAML file** (from a recipe page's export);
- a **GlazeChem text file** (another Glazy export).

Press **Open a file…** for a saved file, or paste into the box. A YAML file can
hold many recipes; the preview shows the first and the summary says how many
more are in the file, because an import fills one new recipe at a time.

Nothing is written until you save. The import fills a new recipe, so the recipe
you had open is not touched.

## 31. Import a recipe from text or a file

**File → Import recipe from text…** or **Ctrl+I**.

1. Paste the recipe, or press **Open a file…**. To read a table from a
   spreadsheet (`.xlsx` or Excel 97-2003 `.xls`), press **Import a table…**:
   the program picks the material and
   amount columns from the header row, and the **Material column** and **Amount
   column** lists change the pick. Amounts may carry a unit or a comma: `25`,
   `25%`, `250 g`, `0.5 kg`, `4 oz`, `1,250`.
2. The preview shows every row with a guessed material, an amount and a section
   choice: **Glaze material**, **Colorant** or **Skip**.
3. Fix any material the program guessed wrongly. Rows it could not match are
   marked and can be created with **Add new material…**.
4. The summary line shows the row count, the base total, the cone and the name
   it found.
5. **Add as new recipe** puts the rows in a fresh recipe. Review, then **Save**.

Text it understands includes `Silica 25`, `Silica: 25`, `Silica 25%`,
`Silica 250 g`, `25 Silica`, `+ Cobalt Oxide 2`, and a `Colorants` heading.

**Recipes from the phone**

The phone app can save a recipe and send it back to this program.

**Sending your recipes to the phone.** Open **File → Import phone recipes…**
and press **Send my recipes to the phone…**. The window asks where to save a
file named `desktop-recipes-YYYY-MM-DD.json`, then writes the recipes it can. A
row with no amount and a recipe with no rows are left out, and the window says
how many recipes it wrote and how many it left out. Send that file to the
phone. On the phone, open **Recipes from the desktop** and choose the file. The
phone adds new recipes and keeps its saved recipes. If a saved recipe on the
phone differs from the file, the phone asks before replacing it. The file
carries no material analyses, so choose your desktop database on the phone too
if you use your own materials. If you change a recipe here after the export,
your copy is kept when that file comes back: the window shows it as changed
here since the last import.

1. On the phone, open **Saved recipes** and tap **Export…**. The phone saves a
   file named `phone-recipes-YYYY-MM-DD.json`. Before it writes the file, the
   phone checks every saved recipe. It stops when a material is listed twice in
   one recipe. It also stops when the amounts of a percent recipe's base
   materials do not add up to 100. Additions do not count toward 100. The
   phone says the same thing under the material rows while you type, so you
   can fix a recipe before you save it. When a material is listed twice, tap
   **Add the amounts into one row**. The two amounts become one row, and the
   other rows stay where they are. The message names each recipe that needs a
   fix. Fix it, then tap **Export…** again. Or tap **OK** to export the
   file as it is.
2. Send the file to this computer. Mail it to yourself, or put it in OneDrive
   and copy it here.
3. Here, open **File → Import phone recipes…**. The window opens at once and
   fills in the newest phone file in Downloads by itself, so choosing is
   optional. Press
   **Choose the phone files…** only for a different file. You can pick several
   files at once there: hold Ctrl and click each one.
4. The window shows each recipe in the **What will happen** column, in these
   words: "Add as a new recipe", "Update the recipe this phone recipe came in
   as before", "Already in your library, the same rows — nothing to do",
   "Older than the copy in your library — kept as it is", "Skip — no row
   matched a material in your library", or "Your copy changed here since the
   last import — kept as it is". Press **Bring these in**.

Things to know:

- Select a row to see what it would change. The line under the table starts
  `Your copy → the phone:` and then names each field that moves, for example
  `Note: “typed here” → “from phone”` or `Name: “Floating Blue” → “Floating
  Blue 6”`. A field that stays the same is not named, and a value that is
  empty shows as `(empty)`. With no row selected, the line says "Choose a row
  above to see the name, cone, note, tags and batch size it would change." A recipe new to your library has
  nothing here to compare with, so its line says "Nothing in this row's note,
  tags or batch size changes." Under that line, a recipe the press would add
  names the rows and the batch weight it would write, for example `Silica
  25 %` and `Cobalt Oxide 1 % (addition)` at a batch of `500 g`, so you can
  check the amounts before the press. A grams recipe names its weights instead of a
  batch. A percent recipe's preview also says what its base rows add up to,
  and how much the additions add on top. A recipe that writes nothing shows no
  rows: it is already here, left out by you, or kept as it is. An update adds a
  small table under that line, headed **What**, **Your copy** and **From the
  phone**, that names every field and every material row the press would
  change, for example `Silica` `25 %` → `30 %`, a new row as `not in the mix` →
  `2 %`, and a row the phone leaves out as `removed`. A recipe whose copy
  changed here, or one the phone saved before your copy, shows the same table
  before you tick it, so you can read the differences without answering the
  question first. The table and the
  sentence in the **Replace?** question come from one comparison, so they
  never name different rows. While the table shows, the line above it stays
  empty, because the table names the fields, so the table sits right under
  the recipes. The line under the table names only the batch and the totals,
  like `At a batch of 1000 g. The base rows add up to 30 %. The additions add
  1 % more.`; a held-back recipe shows no line there, because nothing is
  written until you tick it. A longer table scrolls in its
  own box. On a short screen the window first grows into the free room on the
  screen, so the table is less often cut off. The form scrolls only after
  that, and **Bring these in** and **Close** stay at the bottom of the window,
  in reach.

- The file says which material list it used. If it was the phone's built-in
  list, the window shows a warning above the table before you press **Bring
  these in**. That list is the one this program ships with, so a row whose
  name is not in your library is left out of its recipe. The warning names
  those rows. An older phone file that does not say which list it used
  warns too. A name your library does not have is yours to answer: the **Not
  in your library** column holds a list for each such name, and picking one of
  your materials brings that row in with it. A name your library already has
  needs no list, so that part of the cell is empty and a matched row does not
  look missing; a row with more names keeps the list for the rest. A name you
  pick here keeps a line that says **— saved answer**, so the answer can be
  changed or forgotten in this window too, not only in the next file. Leave
  the list at **Leave it out** and the row stays out. A pick only fills a gap:
  it never changes a name the library already has. If you do not have that material yet, choose **Add
  this material to your library…** at the end of the list. The new-material
  form opens with the phone's name filled in, and the row uses the new
  material as soon as you save it. The file, the plan and the ticks stay.
  The window keeps your answer for that name, so the next phone file that
  sends it is matched without a click. The row says **— saved answer** and
  shows the material, in this window and in the next, so you can see where
  the answer came from. Change it from the same list, or choose **Forget this
  saved answer**: the row then asks for the name again, and so will the next
  file. The answer also goes if
  you delete that material from your library. If a material is added, renamed
  or deleted while this window is open, the window reads the library and the
  saved answers again when you come back to it, so each row is up to date.
  The row, the line under the table and **Bring these in** follow your choice
  at once.
- If two names in one recipe would write the same material here, the window
  says so above the table before you press **Bring these in**. That happens
  when the file sends the same name twice, or when you match a name to a
  material the recipe already has. The line names the recipe and its rows, for
  example `"Twice Glaze": Silica 25 % (from "Silica") and Silica 5 % (from
  "Frostite").` Choose that row and settle it here: **Add the amounts into one
  row** writes one row of 30 %, and **Keep the first row** writes 25 % and
  drops the other. The line under the table, the total and the recipe the
  press writes all follow at once. You can still change one answer or leave
  the recipe out instead. While a ticked recipe has a repeat, **Bring these
  in** writes nothing: a message names the recipe that needs settling, and the
  file stays where it is. The window also selects that recipe, so the two
  fixes show at once. At any time, click a recipe's name in the warning to
  choose its row. Settle it, then press again. To settle every repeat in one
  press, use **Add all the amounts into one row** under the table.
- An update replaces every row of your copy. If the phone's recipe leaves out
  a material that is in your copy, the window says so above the table before
  you press **Bring these in**, and names each row it would remove, like
  `"Loose Glaze": Silica 20 % and Cobalt Oxide 1 % (addition).` Click a
  recipe's name to choose its row. To keep your copy, untick **Bring in?** on
  that recipe: nothing is written for it, and the warning goes.
- Several files at once: choose them all in the picker, then press **Bring
  these in** once. The table shows every file's recipes in turn, and each
  recipe's name has its file under it, so two files with a recipe of the same
  name can be told apart. The files are written in the order you chose them,
  each with its own history line. Each file is planned again just before it is
  written, against the library as the files before it left it, so a recipe
  that two files hold is updated, not added twice; the line under the table
  can therefore change at the press for that file. **Edit → Undo bulk
  change…** takes the whole set back in one step. A file that cannot be
  imported says why and does not stop the ones after it.
- The editor expects a percent recipe's base rows to add up to 100, and this
  window checks the same thing. When they do not (with a little room either
  side), a warning above the table names each recipe and its total, like
  `"Loose Glaze": 97 %.`, before you press **Bring these in**. Addition rows
  are not counted: a colorant adds on top of the base. Choose that recipe's
  row and settle it there: **Make them add up to 100** scales every base row
  and keeps each row's share, and **Leave them as they are** writes the
  amounts the file sent. Click a recipe's name in the warning to choose its
  row. The rows under the table, the total and the warning all follow at once.
  **Make every total add up to 100** does the same for every short recipe in
  one press. The press stays on: a total left as it is does not stop you.
- The file names each recipe's unit, **grams** or **percent**, so a fixed-gram
  recipe comes back a gram recipe. An older file that does not say keeps the
  unit your copy already has.
- The file also carries each recipe's **Notes**, **Tags** and **Batch weight**,
  which you type on the phone in the card at the top. An older file that does
  not carry them keeps the note, tags and batch your copy already has, and an
  empty one clears them here. The batch unit may be `g`, `kg`, `lb` or `oz`;
  the editor converts it to grams for its weight column, and the recipe keeps
  the unit you entered.
- Tag lists are cleaned the same way on both sides: each tag is trimmed and
  made lower case, repeats are dropped, and the list is joined with a comma and
  no space. `blue, matte` becomes `blue,matte`, so a round trip does not
  change it.
- The file is removed after a good import, so it cannot come in twice. First a
  copy goes into `data\phone_imports` beside the database, so you can press
  **Choose the phone files…** and bring it in again if the import was wrong. If
  a recipe names a material this program does not have, or one is in conflict
  or older than your copy, the file is kept. Fix the material, then import the
  same file again, or press **Delete the file**. That button asks once, says
  how many recipes in it would be lost, and removes only the phone file; your
  library does not change. A recipe already in your library is not counted,
  and a file with nothing to lose says so.
- Each kept copy adds a file to that folder, so **File → Phone import copies…**
  lists them with their size and date. **Bring this one in…** opens the import
  window on the copy you picked, so you do not have to find the file. **Delete
  this copy** removes only the one you picked, after it asks. **Delete all but
  the newest 5** removes the older ones after it asks; the recipes in your
  library do not change.
- Each recipe carries the time the phone saved it, and the row shows it in
  the **Phone saved** column. A recipe that is not newer than your copy is
  kept as it is, so an old file cannot write over newer work by itself. Such a
  row shows both times, the phone's and the copy that came in before, like
  `2025-12-10 15:53 — here: 2025-12-11 19:40`, so you can see why it is
  called older. That recipe gets its own **Replace?** tick, unticked, and the file
  stays until you tick it or delete the file. Tick it when the phone's clock
  was behind and its copy is the one you want.
- A recipe whose rows, note, tags and batch size are the same as your copy
  adds no history entry, even when its name or cone changed on the phone. A
  note, tag or batch size that did change still comes in, and the line under
  the table names it before you press **Bring these in** — unless you changed
  that field here after the last import, which asks first. A recipe whose rows
  changed on the phone is updated too, and that change goes into **File →
  Recipe history…**.
- If you changed that recipe here after the last import — its rows, name,
  cone, note, tags or batch size — the window keeps your copy and says so.
  Nothing is written for it. An older file that sends no note, tags or batch
  size cannot change them here, so it never asks about them. Each such recipe has
  its own tick in the **Replace?** column, and it starts unticked. Tick only
  the recipes you want the phone's rows for, then press **Bring these in**.
  Ticking asks once, "Replace your copy with the phone's rows?". The question
  names each row that differs, like `Silica 30 % → 35 %`,
  `EPK Kaolin 5 % (added)` or `Cobalt Oxide 1 % (removed)`, then shows the
  same line, so you see your note, tags and batch size and the phone's. Press
  **No** to keep your copy; the tick goes off again. The file is kept until no
  recipe in it is left in conflict.
- Do you not want one of the recipes? Untick **Bring in?** on its row. Its
  line then says **Left out by you — not brought in**, and nothing is written
  for it, not even its phone id, so a later file can still bring it in as a
  new recipe. The summary counts the recipes you left out, and so does the
  line for that file in **Earlier imports**, so a file that brought in fewer
  recipes than it held says why. If you leave every recipe out, **Bring these
  in** stays off and the file is kept, so you can   change your mind. A recipe you left out does not keep the file when the
  others come in.
- A file with many recipes? Press **Tick none** above the table to leave them
  all out, then tick the few you want. **Tick all** ticks every row again.
  These two buttons act on **Bring in?** only: each **Replace?** tick still
  asks its own question, because one answer must never stand for another
  recipe's rows.
- If an import was wrong, open **Edit → Undo bulk change…** and choose
  **Phone import**. It puts the library back in one step, and the history
  line for that import then ends **undone**, so the list does not claim
  recipes that are gone. It then asks once whether to remove the copy the
  import kept: say **Yes** and that file goes from `data\phone_imports`
  too, so it cannot be brought in again. An import that wrote nothing does
  not appear in that list. The newest import can also be undone from this
  window:   press **Undo the newest import**, under the list, and the library goes back to
  how it was before that import. When several files came in together, one
  press takes them all back, and the message names every file it undid. The
  copy the import kept stays, so you can
  still bring the file in again. Press the button again and the
  import before that one is taken back too: it works down the list, newest
  first. It is off when no line is left that it can take back, and the space
  beside it says why: no import has come in yet, every line was undone
  already, or the newest import wrote nothing to change.
- The window keeps a short list of the last five imports under the table, in
  **Earlier imports**: the file's name, the day the phone made it, and what it
  changed, such as "1 added" or "2 updated", and which fields moved, such as
  "note, tags and batch size changed" or "name and cone changed". The message
  after an import names the same fields, as in "1 updated. Name and cone
  changed." A good import removes the file, but the copy
  in `data\phone_imports` stays, so that line and that copy are what is left
  of it. Undo does not remove the line; it marks it **undone**.

**Firing results and photos from the phone**

The phone app can add firing results and photos to a saved recipe. The export
file carries them to this program.

1. On the phone, save the recipe first. The **Firing results** card then shows
   the **Add a firing** form. Type the date fired, cone fired, atmosphere,
   surface result, defects and notes. Choose a photo in **Photo**, then tap
   **Save firing**. The phone shrinks the photo to at most 1600 pixels on its
   long side and saves it as JPEG.
2. The phone keeps the firing result and its photo offline. Each result shows
   under the recipe, newest first. Tap the photo to open it or close it.
3. Tap **Export…** in **Saved recipes**. The file includes each recipe's firing
   results and photos. The line under the button says how many firing results
   went into the file.
4. Send the file here and use **File → Import phone recipes…** as in the steps
   above. The import adds each new firing result to its recipe as a firing test
   in the **Firing History** tab. The photo goes into the recipe's photo folder.
   This also works when the recipe rows did not change on the phone.

Things to know:

- The import keeps a note of each firing result it has brought in. Importing
  the same file again adds no second firing result and no second photo. The
  message then says `Firing results: 1 firing result already here.`
- The message after an import and the **Earlier imports** line count the firing
  results, for example `Firing results: 1 firing result added.` **Edit → Undo
  bulk change…** takes the firing results back with the rest of the import. The
  photo files stay in the recipe folder. **Tools → Photo cleanup…** finds them
  later.
- Defects are split at commas and line breaks. A defect written twice in one
  firing result is kept once.
- If a photo cannot be read, the firing result still comes in without a photo.
- Adding a firing result also moves the recipe's saved time on the phone.
  Export the file again to send new firing results for a recipe whose rows did
  not change.
- If the recipe is kept as it is here (older, or changed here since the last
  import), its firing results stay out. Tick **Replace?** on that recipe to
  bring its rows and firing results in.
- You can change a firing result only in this program, not on the phone. A
  firing result removed on the phone stays in this program. Deleting a recipe
  on the phone does not delete it here.

**Remove a firing result on the phone.** Tap **Remove** under a firing result.
If the firing result has a photo, the phone asks `Delete the firing result from
2026-12-15 and its photo? This cannot be undone.` Without a photo, the question
does not name a photo. Tap **OK** to delete the firing result and its photo.
Tap **Cancel** to keep both.

**Delete a recipe on the phone.** A recipe with no firing results goes at once.
If the recipe has firing results, the phone asks first, for example `Delete this
saved recipe with 1 firing result and 1 photo? This cannot be undone.` The
question counts the firing results and their photos. Tap **OK** to delete the
recipe, its firing results and their photos. Tap **Cancel** to keep all of
them.

**Example: a note from the phone**

Your copy here has the note `cone 6 test`, the tag `blue`, and a 1000 g
batch.

1. On the phone, open that recipe. In **Notes**, replace `cone 6 test` with
   `Fired well at cone 6`. In **Tags**, type `blue, matte`. In **Batch weight**,
   type `2000` with unit `g`. Leave the rows as they are. Tap **Save recipe**,
   then **Export…**.
2. Send the file here and open **File → Import phone recipes…**.
3. Select the recipe's row. The line under the table says `Your copy → the
   phone: Note: “cone 6 test” → “Fired well at cone 6”; Tags: “blue” →
   “blue,matte”; Batch weight: “1000 g” → “2000 g”.`
4. Press **Bring these in**. Open the recipe: the note, tags and batch are
   there, and the rows did not change. The tags are stored as `blue,matte`,
   without the space.

## 32. Library archive

**Tools → Library archive…** moves the whole library as one file.

- **Export**: choose a path, press **Export**. The file holds recipes, materials,
  firings, clay bodies, projects and tests.
- **Inspect**: check a file before importing it.
- **Import**: choose the file, press **Import**. It reports what it added and
  what it skipped.

Some things are deliberately not in the archive because they describe this
computer, not the library: the stock movement history, the undo journal, buckets
and their amounts, and suppliers. Referenced photos, including Lookbook
uploads and their notes, are included. To move unreferenced files too, copy the
whole folder (Part 9).

---

# Part 9 — Protecting your work

## 33. Check my library

**Tools → Check my library…** asks six questions at once and puts everything
that needs a fix in one list:

- **Materials audit** — an analysis that is missing, does not add up, or was
  never confirmed, for a material a saved recipe uses. Section 27.
- **Duplicate materials** — two or more rows that look like the same real
  material. Section 26.
- **Database backup** — no backup yet, or the newest one is old. Section 34.
- **Unused photo files** — files in the photo folder that no firing test,
  uploaded glaze photo or hero photo points at. **Tools → Photo cleanup…**
  removes them.
- **Low stock** — a material at or below its reorder point. Section 9.
- **Starter aliases** — a starter material missing a name the program ships
  with, such as **Silica 400 mesh**. Section 26.

Each row says which check found it, what it is, what is wrong, and where to fix
it. **Double-click** a row to go straight there, with the item already chosen:
the **Materials Audit** tab, **Inventory**, the merge window on that pair of
materials, **Photo cleanup**, or the backup and starter-alias commands. The
backup command asks first, and the alias command shows its plan first. The line
at the top counts the problems and names the checks that found them.

The **Guide** button opens this guide. After a fix, the status bar at the bottom
of the main window keeps the new count.

A check with no problems is not listed, so a short list is a good sign. The
count at the top always names all six, so "nothing here" means every check ran,
not that a check was skipped.

The window only reads. It adds no material, deletes no file and makes no
backup. Fix a row in the place it names, then press **Re-check**.

Run it after a day of changes, before you export an archive, and before you
move to a new computer.

## 34. Backups

Your library database is one SQLite file: `data\glaze_analyzer.db`. Your
photos live beside it in `data\recipe_files`.

- **File → Back up database now** (**Ctrl+B**) writes a dated copy into
  `data\backups`, with a matching `.files` photo folder beside it. It is safe
  to do this while the program is open.
- **File → Copy latest backup to…** writes the backup and its matching `.files`
  photo folder wherever you point it: a USB stick, a synced folder, another
  drive. This is the one that survives losing the computer.
- Backups rotate. **Edit → Preferences…** sets how many to keep.

The status bar tells you when the newest backup is missing or older than the
number of days set in Preferences. **Tools → Check my library…** uses the same
**Warn after** days for its backup check. Do not ignore that line.

## 35. Verify and restore

**File → Verify backups…** checks a backup file: its integrity, its hashes and
its photo references. It can also restore the file into a scratch folder so you
can look before you trust it. Buttons: **Verify**, **Restore to a scratch
folder…**, **Restore this backup…**.

**File → Restore from backup…** replaces the open database with a backup, and
restores the photos from its matching `.files` folder when that folder is there.
It asks first. The program keeps a copy of the current file before it replaces
it, so a wrong choice is recoverable.

If the database fails its integrity check at startup, the program says so and
points you at Restore. Do that before saving more work.

## 36. Moving to a new computer

1. On the old computer: **Ctrl+B** to make a fresh backup, then **File → Copy
   latest backup to…** and point it at the USB stick. Keep both the backup
   file and the `.files` photo folder beside it.
2. Copy the whole program folder as well, or install a fresh copy of it.
3. On the new computer: start the program once so it makes its data folder.
   Close it.
4. Copy the backup file and its `.files` folder to the new computer. Open
   **File → Restore from backup…** and pick the backup file. This restores
   the database and brings the photos into `data\recipe_files`.
5. Start the program and check that the recipe count looks right.

Alternative for the recipes alone: **Tools → Library archive…**, export on the
old machine, import on the new one.

---

# Part 10 — Reference

## 37. Preferences

**Edit → Preferences…**

- **New recipes use**: Percent or Grams as the starting unit.
- **Keep this many backups**: how many rotating backups stay.
- **Warn after**: days before the status bar and **Check my library** warn that
  the newest backup is stale.
- **Autosave drafts every**: seconds between recovery-draft saves for an edited
  recipe that is not saved yet.
- **Reopen the recipe that was open last time**: on or off.

Every control in this window, and in the **Stock history** window, has a name
that a screen reader announces, a visible label, and a keyboard order that
follows the form from top to bottom. A balance that does not match its
movements says so in words, so the colour is not the only clue.

## 38. Keyboard shortcuts

| Keys | Action |
| --- | --- |
| Ctrl+B | Back up the database now |
| Ctrl+I | Import a recipe from text |
| Ctrl+F | Jump to the recipe search box |
| Ctrl+K | Search everything |
| Ctrl+Shift+Z | Redo in the recipe editor |
| F1 | Open this guide |

Inside a text field, the usual Windows keys apply: Ctrl+Z undo, Ctrl+Y redo,
Ctrl+A select all, Ctrl+C and Ctrl+V.

## 39. Troubleshooting

**A material is not in the list.**
Type its name in the material box; the dropdown offers **Add new material…**.
Or use **Materials Database → Add material…**.

**The chemistry numbers are blank or strange.**
Open **Materials Audit**. A material with a missing oxide or a missing LOI
cannot be calculated properly. Fix the analysis, or replace the material.

**Every row says I am short.**
You have not entered stock for those materials. Open **Inventory…** and add
them, or accept the shopping list.

**A stock row says "can't compare".**
Its unit is not g, kg, lb or oz. Change the unit, or move the amount into one of
those.

**The recipe's weight column shows nothing.**
The recipe is in Grams mode, where each row is already a weight, or the batch
weight is zero. Set the batch weight.

**Glazy does not import my text correctly.**
Check the name line and any local material names. See section 30. The materials
and amounts are the reliable part.

**I lost a recipe.**
Check **File → Recipe history…** on that recipe (if it still exists), then
**File → Restore from backup…**. The backup folder keeps the number of copies
set in **Edit → Preferences…** (5 at first).

**The program says the database failed its integrity check.**
Restore from backup before doing more work. Do not keep saving.

**The window opened on a tab I do not want, or the wrong size.**
It remembers the last tab and the window position. Change the tab; the size and
position are saved when you close it.

**I need the instructions again.**
Open **Help → User Guide**. It opens this guide: the PDF beside the program, or
`USER_GUIDE.md` when you run the program from source.

**I want a clean library.**
Back up first. Then delete the recipes you do not want, or use
**Tools → Library archive…** to export what you want to keep and start a fresh
database.

**The phone page says "A newer version is ready."**
Your phone still holds the old copy of the page. Tap **Reload** on that
note. The phone then opens the new copy. If the note comes back, the phone
has no signal: open the page again when you are online.

## 40. Words used in this guide

**Batch weight** — the total grams of base materials you are going to mix.
Colorants sit on top of it.

**COE** — coefficient of expansion. How much a material grows when it is hot.
Here it is estimated from the oxide analysis, not measured.

**Cone** — a numbered temperature marker used by potters. Cone 6 is roughly
1220 °C.

**Limit set** — a list of low and high oxide ranges used as a checklist.

**LOI** — loss on ignition. The part of a material that burns away or leaves as
gas when fired.

**Percent recipe** — the base materials add to 100, and you choose a batch
weight to weigh from.

**Grams recipe** — each row is an absolute weight, for a fixed batch.

**SG** — specific gravity. The density of a mixed glaze compared with water.

**Stull chart** — a plot of silica against alumina with the classic glaze
zones.

**UMF** — unity formula. The recipe's oxides recalculated so the fluxes total
1.0. The standard way to compare glazes.

**Verified material** — an analysis that someone checked against a supplier
sheet or a reliable source.

## 41. What the numbers can and cannot tell you

The program is honest about its limits, and you should be too when you use it.

- **Oxide analyses are averages.** Real materials vary by supplier, mine and
  batch. Gerstley borate and ball clays vary a lot. The seeded figures are
  typical published values, not certificates.
- **COE and cone are estimates**, made from those averages. Two glazes a tenth
  apart in COE are not meaningfully different.
- **The Stull chart, the durability triangle and the boron chart are maps, not
  laws.** They tell you which direction to move and what to test next.
- **The solver matches a formula.** It cannot tell you how the glaze looks,
  feels, or holds up in a dishwasher.
- **Only a fired test, repeated, tells you what a glaze does.** Record those
  tests. The program gets more useful each time you do, because the advice and
  the comparisons are built on your own results.
