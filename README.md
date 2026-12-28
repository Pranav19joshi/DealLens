# DealLens

**What is this company really worth, and is the asking price fair?**

Type a stock ticker, upload a company's PDF or fill in the figures yourself. DealLens estimates a fair value, looks for risks, judges the asking price and writes a short deal memo.

![DealLens results for Tata Consultancy Services: verdict, fair value, asking price and stock market value](docs/results.jpg)

It works best for US and Indian companies, which it was built and tested on. Companies from other countries, such as Spotify or Rakuten, and PDFs in other currencies also work: their figures are converted to US dollars, and a note reminds you to treat the value with extra care. It runs on your own computer.

**Contents:** [A quick tour](#a-quick-tour) · [How it works](#how-it-works) · [Setup](#setup) · [Run](#run) · [Project layout](#project-layout) · [Accuracy](#how-accurate-is-it) · [Known limits](#known-limits)

## A quick tour

### 1. Choose a company

Type a ticker such as `TCS.NS` or `NKE`, or switch to **Company PDF**. The asking price is optional: without one you get the value and the risks, but no verdict on the price. Earlier runs are listed below.

![Start page with the ticker form and past runs](docs/start.jpg)

The run shows its progress live. You can refresh or close the page and it keeps going.

### 2. Read the verdict

The top of the results page, shown at the start of this README, compares the fair value, the asking price and the stock market's own value on one line. Below that are the risk level and how far values like this one usually miss. The rest is split into four tabs.

### 3. See where the value comes from

The **Value** tab shows each method, its range and how much it counts. Drag a slider to try your own growth, profit margin or discount rate. Everything recalculates straight away and uses no AI tokens.

![Value tab with the three methods and the future cash sliders](docs/value.jpg)

### 4. Check the similar companies

The **Similar companies** tab shows what investors pay for each one and why it was picked. Untick any that don't fit.

![Table of similar companies with their multiples, growth and margins](docs/companies.jpg)

### 5. Go through the risks

The **Risks** tab combines warning signs in the figures with problems found in the news, a US company's report or your PDF. Each written risk has a quote and a link to its source. If the quote can't be found there, the risk is marked unverified and doesn't count.

![Risks with their severity, quotes and sources](docs/risks.jpg)

The last tab, **Memo**, sums it all up in a text you can copy.

### Using a PDF

Upload an annual report, yearly results or a pitch document with yearly figures. DealLens finds the profit and loss, balance sheet and cash flow pages, then shows every number next to the row and page it came from. Nothing is valued until you confirm.

![Checking figures copied from Nike's annual report, each with its page number](docs/confirm.jpg)

Parts of the text are sent to the AI provider, so don't use confidential files with a free plan. Scanned PDFs without text don't work.

### Private companies without a PDF

On the **Company PDF** tab, choose **No PDF? Type the figures**. Only sales are required, but profit, last year's sales, debt and cash make the value much better. With sales alone, the confidence is always Low.

## How it works

One fixed pipeline runs seven stages in order. The AI has four small jobs, and Python does the rest.

```mermaid
flowchart LR
    A[Extract] --> B[Validate] --> C[Peers] --> D[Risk] --> E[Valuation] --> F[Verdict] --> G[Memo]
    P([Asking price]) -.-> F
    classDef ai fill:#0b2a4a,stroke:#3291ff,color:#ffffff
    class A,C,D,G ai
```

Blue stages use AI. Extract uses it only for PDFs.

| Stage | What happens |
|---|---|
| Extract | Ticker: gets statements and prices from Yahoo Finance. PDF: AI copies the figures, code finds each one on its page |
| Validate | Looks for figures that don't add up. For a PDF, you check and confirm the numbers |
| Peers | AI suggests similar companies, code checks each one |
| Risk | Code checks debt, interest, margins and cash. AI reads recent news and a US company's newest report, or the PDF |
| Valuation | Code works out the value with three methods and mixes them |
| Verdict | Code compares the asking price with the fair value and the risk |
| Memo | AI writes the text, code fills in the numbers |

### The value

| Method | Share | Idea |
|---|---|---|
| Similar companies | 42% | What investors pay for similar listed companies, for each unit of profit (EBITDA), or of sales if there is little profit |
| Learned prices | 40% | How 768 listed companies are priced, given their growth, margins and other figures |
| Future cash (DCF) | 18% | What the next 10 years of cash, and everything after, is worth today |

If a method can't be used, the others take over its share. With debt above 70% of the company's value, only the learned prices are used, and only if the company makes a profit.

### The verdict

A price within 15% of the fair value counts as close.

| | Low risk | Medium risk | High risk |
|---|---|---|---|
| **Price well below fair value** | Strong Buy | Buy with Protections | Potential Value Trap |
| **Price close to fair value** | Fair Deal / Negotiate | Negotiate Down | Hard Pass |
| **Price well above fair value** | Overpriced | Hard Pass | Hard Pass |

With fewer than 4 similar companies, or no reliable value, the verdict is Manual Review.

### Keeping the AI honest

- **Python does all the math and picks the verdict.** The AI never calculates a value.
- **AI answers are checked.** Suggested companies must exist and pass checks on their figures. A risk only counts if its quote is found in the source. A figure that isn't in the PDF is never used.
- **The asking price can't influence the valuation.** Only the verdict and the memo see it. If a PDF states a price, it is removed before the AI reads the text.
- **Runs can be resumed.** Every stage is saved, so a retry continues from the one that failed.

## Setup

You need Python 3.12 or newer, Node.js, and one AI: a free API key from [Groq](https://console.groq.com/keys) or [Google AI Studio](https://aistudio.google.com/apikey), or [Claude Code](https://code.claude.com/docs/en/setup) signed in to your own account. The commands are for Windows PowerShell.

```powershell
git clone https://github.com/Pranav19joshi/DealLens.git
cd DealLens
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e . --group dev
copy .env.example .env
```

Put your key in `.env`, or set `LLM_PROVIDER=claude` there, which needs no key. Then build the website:

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

## Run

Start the website, then open http://127.0.0.1:8000:

```powershell
.venv\Scripts\python.exe -m api
```

Or use the command line. The price is for all the shares, in INR crore for companies that report in rupees and USD million for all others:

```powershell
.venv\Scripts\python.exe -m deallens TCS.NS --price 900000
```

Each run is saved in `runs/`, including the memo as `deal_memo.md`.

Run the tests, which need no internet or API key:

```powershell
.venv\Scripts\python.exe -m pytest
```

## Project layout

| Folder | Contents |
|---|---|
| `deallens/engine/` | The valuation math; no AI, network or web code |
| `deallens/stages/` | Extract, peers, risk and memo |
| `deallens/llm/` | Groq, Gemini and Claude, behind one interface |
| `deallens/data/` | Yahoo Finance prices, news, company reports, exchange rates and PDF reading |
| `api/` | FastAPI server |
| `frontend/` | Next.js, React, TypeScript and Tailwind |
| `config/` | Valuation settings and market rates |
| `prompts/` | Instructions given to the AI |
| `evals/` | The accuracy test, its results and the script that learns prices from listed companies |
| `tests/` | Tests, including an Excel sheet the engine is checked against |

## How accurate is it?

Expect a typical miss of about 40%. Use the value as a starting point, not as a price.

Tested on Dec 27, 2026 on 30 companies drawn at random (15 Indian, 15 US), none of them used while building DealLens. The rules were fixed first and scored once. The yardstick is the stock market price, which isn't always right either.

| Method | Companies valued | Middle miss | Within 25% of the market |
|---|---|---|---|
| **DealLens** | 29 of 30 | 39% | 9 |
| DealLens before learned prices were mixed in | 28 of 30 | 43% | 11 |
| Only similar companies | 30 of 30 | 57% | 11 |
| Only future cash (DCF) | 26 of 30 | 50% | 8 |
| Only learned prices | 28 of 30 | 43% | 8 |
| Just the industry's usual multiple | 28 of 30 | 69% | 8 |

- **It beat the industry's usual multiple** by more than chance would explain, and was closer for 17 of 27 companies. In the test before this one, with older rules, it didn't.
- **Mixing in learned prices helped a little, but that isn't proven.** Fewer values were within 25%, while the very large misses shrank.
- **US companies did much better than Indian ones:** a middle miss of 23% against 66%. Some of the Indian companies cost over 100 times their yearly profit, which no method here can explain. In the test before, India did better than the US.
- **The range held the market price for 13 of 29 companies.** It is built to do that half of the time.
- **Confidence only warns about bad values.** Over the last three tests, High and Medium were both within 25% for 43% of companies, and Low for 25%.
- **Changed since this test:** up to 10 similar companies instead of about 6, loss-making companies can be compared by sales, and stakes in other companies are counted. On 100 companies from the earlier tests, the average miss fell by about 2%, which could be chance. Companies with little or no profit gained the most, but only 9 were checked.
- **Earlier tests, on other companies and with older rules:** middle miss 44%, 31% and 38%. Thirty companies is a small sample, so expect the number to move.

**Finding risks:** an AI wrote 16 serious problems and 8 harmless sentences, which were hidden in 4 real reports. With Claude, DealLens found 13 of the 16 and never called a harmless one a risk. The first version found 2, because it read too little of each report. Groq's free plan still reads only a few passages, so it misses far more.

**PDF reading:** 21 of 24 figures from 4 real reports matched Yahoo within 1%. One of the others was a row the AI had skipped.

Not tested: private companies, which have no market price to compare with.

Show the full results:

```powershell
.venv\Scripts\python.exe -m evals.run --report
```

Repeat the risk test, with your own reports in `pdf/`:

```powershell
.venv\Scripts\python.exe -m evals.risks
```

## Known limits

- Values for heavy debt, thin profit and very expensive stocks are often far off. See above.
- Investors pay extra for some famous brands, and this doesn't capture it: Coca-Cola comes out at about half its market price.
- Stakes in other companies count at their value in the books, which can be far below what they would sell for. They aren't read from PDFs.
- Companies that report in another currency are converted at the latest exchange rate and valued with US interest rates. No accuracy test covers them, and Yahoo's figures for some countries have gaps.
- Small UK companies often file accounts without sales or profit. Those can't be valued unless you type the figures in.
- Results depend on which similar companies the AI picks, and those can change between runs.
- Company reports are read only for US-listed companies, and only when Yahoo has them. For Indian companies, upload the annual report as a PDF.
- A long report is read in part: the passages most likely to describe a problem, chosen by code.
- Reading a long report with Claude uses about 50,000 extra tokens.
- The AI can miss a row of a PDF or pick a wrong one, so the confirm screen matters.
- Interest rates in `config/market.yaml` are updated by hand.

DealLens is a learning project, not investment advice.
