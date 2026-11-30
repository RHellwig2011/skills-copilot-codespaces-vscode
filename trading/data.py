"""Download and cache daily adjusted prices (Yahoo) and Ken French monthly data."""
import io, os, zipfile, urllib.request
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "data")

ETFS = [
    # US equity / style / intl
    "SPY", "QQQ", "IWM", "MDY", "EFA", "EEM", "VNQ",
    # sectors (9 originals; XLRE/XLC too young for the long window)
    "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY",
    # bonds
    "SHY", "IEF", "TLT", "LQD", "TIP", "HYG",
    # real assets
    "GLD", "DBC",
]


def load_prices(refresh=False):
    path = os.path.join(CACHE, "etf_prices.csv")
    if os.path.exists(path) and not refresh:
        return pd.read_csv(path, index_col=0, parse_dates=True)
    import yfinance as yf
    px = yf.download(ETFS + ["^IRX"], start="1993-01-01", auto_adjust=True,
                     progress=False)["Close"]
    os.makedirs(CACHE, exist_ok=True)
    px.to_csv(path)
    return px


def cash_daily_return(px):
    """Daily T-bill return from the 13-week yield (^IRX, percent annualised)."""
    y = px["^IRX"].ffill() / 100.0
    return (y / 252.0).shift(1).fillna(0.0)


def _french_zip(name):
    url = ("https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
           f"{name}_CSV.zip")
    path = os.path.join(CACHE, f"{name}.csv")
    if not os.path.exists(path):
        raw = urllib.request.urlopen(url, timeout=60).read()
        z = zipfile.ZipFile(io.BytesIO(raw))
        txt = z.read(z.namelist()[0]).decode("latin-1")
        with open(path, "w") as f:
            f.write(txt)
    return open(path).read()


def _first_monthly_block(txt):
    """Parse the first table (monthly, value-weighted) of a French CSV."""
    lines = txt.splitlines()
    out, header, started = [], None, False
    for ln in lines:
        parts = [p.strip() for p in ln.split(",")]
        if not started:
            if len(parts) > 1 and parts[0] == "" and header is None:
                header = parts[1:]
                started = True
            continue
        if len(parts[0]) == 6 and parts[0].isdigit():
            out.append(parts)
        elif out:
            break
    df = pd.DataFrame([r[1:] for r in out], columns=header,
                      index=pd.to_datetime([r[0] for r in out], format="%Y%m"))
    df = df.apply(pd.to_numeric) / 100.0
    df.index = df.index + pd.offsets.MonthEnd(0)
    return df.where(df > -0.99)  # -99.99 = missing


def french_factors():
    return _first_monthly_block(_french_zip("F-F_Research_Data_Factors"))


def french_momentum():
    return _first_monthly_block(_french_zip("F-F_Momentum_Factor"))


def french_industries(n=10):
    return _first_monthly_block(_french_zip(f"{n}_Industry_Portfolios"))


def french_daily_factors():
    """Daily Mkt-RF, SMB, HML, RF since 1926 (decimal returns)."""
    txt = _french_zip("F-F_Research_Data_Factors_daily")
    out, header = [], None
    for ln in txt.splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if header is None and len(parts) > 1 and parts[0] == "":
            header = parts[1:]
        elif len(parts[0]) == 8 and parts[0].isdigit():
            out.append(parts)
    df = pd.DataFrame([r[1:] for r in out], columns=header,
                      index=pd.to_datetime([r[0] for r in out], format="%Y%m%d"))
    return df.apply(pd.to_numeric) / 100.0
