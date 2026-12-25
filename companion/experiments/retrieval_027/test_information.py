import json
from pathlib import Path
import unittest

from companion.experiments.retrieval_023.prototype import BM25
from companion.experiments.retrieval_027.features import describe, extract, validate
from companion.experiments.retrieval_027.study import run


class Features(unittest.TestCase):
    def setUp(self):
        self.index = BM25({1:"海风 GPT 明天",2:"海风 下雨",3:"停雨"})
        self.profile = describe(self.index)

    def get(self,q):
        return extract(self.index,q,self.profile)

    def test_no_terms(self):
        self.assertTrue(self.get("")["empty"])
        self.assertIsNone(self.get("")["features"]["coverage"])
        self.assertTrue(self.get("G.P.T.")["filtered"])
        self.assertEqual(self.get("G.P.T.")["features"]["tokens"],0)

    def test_unknown(self):
        a = self.get("白云")
        self.assertEqual(a["unknown"],["白云"])
        self.assertIsNone(a["features"]["total"])
        self.assertEqual(a["features"]["coverage"],0)

    def test_repeat(self):
        a = self.get("海风！海风")["features"]
        self.assertEqual(a["repeated"],2*a["total"])
        self.assertEqual(a["unique"],1)

    def test_tokenization(self):
        self.assertEqual(self.get("gPt")["df"],{"gpt":1})
        self.assertFalse(self.get("海 风")["df"])
        self.assertEqual(self.get("海风")["df"],{"海风":2})

    def test_reorder(self):
        self.assertEqual(self.get("明天，下雨")["features"],self.get("下雨，明天")["features"])

    def test_ties(self):
        rows = [["dev","a","GPT",0,"a"],["hold","b","下雨",2,"b"]]
        results = run(rows,self.index)["report"]["all"]
        self.assertEqual(results["peak"]["scores"][0][2],.5)
        self.assertEqual(self.get("GPT")["features"]["above75"],0)
        self.assertEqual(self.get("GPT")["features"]["single"],1)

    def test_bad_idf(self):
        for x in [float("inf"),float("nan")]:
            self.index.idf["海风"] = x
            with self.assertRaises(ValueError):
                describe(self.index)
            with self.assertRaises(ValueError):
                self.get("海风")

    def test_sample(self):
        samples=json.loads(Path(__file__).with_name("synthetic.json").read_text("utf8"))
        validate(samples)
        for row in (samples[0],["hold","noise","新",0,"新"],["dev","a","新",3,"新"]):
            with self.assertRaises(ValueError):
                validate(samples+[row])
