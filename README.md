# whole-review

A review you can run again. The same steps each time, one page that starts with what was done and what was not, and a check of your own agents' claims.

Teams that work with AI agents review their work often: are the sites up, did the backup run, what did it cost, what did the agents say they did. Each review written by hand skips different steps, and a step that quietly failed looks the same as one that passed. This tool makes the review a list of steps in a data file. A step is **done**, **done, with findings**, or **not done, because ...**. The page starts with that count, and it never calls itself complete while one step is not done.

![The page of the made-up bike shop: six steps, one of them not done, and the findings by weight](docs/page.png)

## Try it in two minutes

Python 3.10 or newer, nothing to install.

```
python3 whole_review.py --settings example/settings.json run
```

The example is a made-up bike shop, Harbor Lane Bikes. Six steps run against the files in `example/data`. You get:

```
6 steps: 2 done, 3 done with findings, 1 not done.
  NOT DONE Newsletter: readers: its program is gone (.../example/probes/newsletter_readers.py)
This review is NOT complete.
```

The disk step looks at your own disk: if it is nearly full, that step has a finding too and your count reads `1 done, 4 done with findings`. The messages call the command `whole-review`; from this folder that is `python3 whole_review.py`.

Open `example/state/WHOLE_REVIEW.html`. The booking page answers 200 and is empty, which is a finding, not a pass. The backup is 4 days old. The newsletter step points to a program that does not exist, so it is not done and the exit code is 2. Change a number in `example/data/orders.csv`, run again, and the page shows what changed since the run before.

## A step is data

```json
{"id": "03_orders", "title": "Orders", "question": "How many orders and refunds came in 7 days?",
 "commands": [{"name": "orders", "argv": ["python3", "{pkg}/example/probes/orders.py", "{pkg}/example/data/orders.csv"], "timeout": 30}],
 "numbers": {"orders": {"from": "orders", "key": "orders_7_days", "type": "int", "min": 0},
             "refund_share": {"from": "orders", "key": "refund_share_pct", "min": 0, "max": 100}},
 "require": ["orders", "refund_share"],
 "findings": [{"key": "refunds-high", "if": "refund_share > 5", "weight": 3, "say": "{refund_share}% of the orders were refunded"},
              {"key": "orders-fell", "if": "orders * 2 < prev_orders", "weight": 4, "say": "Orders fell from {prev_orders} to {orders}"}]}
```

- **commands**: any program, each with a time limit. A command that hangs is stopped and the step is not done.
- **numbers**: read from a line `key=value` or with a `regex`. `min` and `max` say what can be true. A share of 340 percent makes the step not done.
- **require**: without these numbers the step is not done. A program that ends quietly and says nothing does not pass.
- **findings**: plain conditions. `prev_NAME` is the number of the run before. A condition with a missing number does not hold; nothing is guessed.
- `finding_exit`: exit codes with which a checking program says "I looked, and something is wrong". `must_match`: what a real answer contains.
  `only_if_older`: do not make a slow result again while the last one is fresh. `reader`: a small program that turns a long answer into numbers.

A probe is a small program that asks one question and prints `key=value` lines. It can also print lines that start with `FINDING`, `CHANGE`, `NOTE` or `NOT_DONE`, separated by tabs (see `probes/_p.py`).

## The audit of your own agents

Agents end their work with sentences like "all tests pass", "the page is live", "3 times faster". Some of these are not true. The second part draws such sentences at random and has somebody try them.

```
python3 whole_review.py --settings example/settings.json claims --days 7 --n 6
python3 whole_review.py --settings example/settings.json verdict D01-01 held --proof "grep -c 'Repairs from 29' example/data/shop.html -> 1" --by reader-one
python3 whole_review.py --settings example/settings.json page
```

- The draw has a seed that is written down. The same seed on the same logs gives the same claims. It goes round the agent programs and the subjects, and takes no second claim from a session while others wait.
- Each claim gets a small form: the claim, where it stands, what would prove it.
- A verdict is `held`, `partly`, `failed` or `unclear`. It is refused without a proof that names what was run and what came back. It is refused when the judge is the session that made the claim.
- The page shows the share that held with its range (Wilson, 95 percent) and the trend over the draws. Until every claim has a verdict it says how many are open.

The reader of session endings understands the logs of Claude Code, Codex and Antigravity (`whole_review/sessions.py`). It reads only the end of each file. Add a reader for another program there.

## What it does not do

- It does not judge claims. A person or an agent does that, and has to show the proof.
- A judge who gives a false name is not caught.
- It does not repair anything. With `run --tasks` it hands each heavy finding once to your task list (the command stands in the settings).

## Works well with

- [prompt-atlas](https://github.com/Amarel-Taylor-Scott/prompt-atlas): a map of what you asked your agents for. This tool checks what they said they did.
- [session-org-brain](https://github.com/Amarel-Taylor-Scott/session-org-brain): reads the logs of 19 agent programs and exports. A model to follow when you add a reader here.

## Files

`whole_review/engine.py` runs steps and decides. `page.py` writes the page (one HTML file, no outside files, fits a phone). `claims.py` draws, files and counts. `sessions.py` reads how sessions ended. `tests/` breaks steps on purpose: a hang, nonsense, a program that is gone, an empty answer, a page with status 200 and no content. Run them with `python3 -m unittest discover -s tests`.

License: MIT.
