import io
import unittest
import zipfile
from datetime import date
from marketmind.services.exchange_reports import directory, parse_report


class ExchangeTests(unittest.TestCase):
    def test_csv_and_archive_match_isin(self):
        raw = (b"Src,TradDt,ISIN,FinInstrmTp,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
               b"NSE,2026-12-17,A,STK,10,12,9,11,50\n"
               b"NSE,2026-12-17,B,STK,10,12,9,11,50\n")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("prices.csv", raw)
        for payload in (raw, buf.getvalue()):
            rows = parse_report(payload, "NSE", date(2026,12,17), {"A": ("A&B","Name")})
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["symbol"], "A&B")
            self.assertEqual(rows[0]["close"], "11")
            with self.assertRaises(ValueError):
                parse_report(payload, "BSE", date(2026,12,17), {})

    def test_bad_directory_is_rejected(self):
        with self.assertRaises(ValueError):
            directory("NSE", lambda name: b"access denied")
