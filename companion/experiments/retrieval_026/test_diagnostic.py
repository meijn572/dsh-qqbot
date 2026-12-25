import unittest
from companion.experiments.retrieval_024.demo import example
from companion.experiments.retrieval_024.search import Search
from companion.experiments.retrieval_026.capture import capture, validate, token, summary
from companion.experiments.retrieval_026.evaluate import report, metrics, scan


class Diagnostic(unittest.TestCase):
    def setUp(self):
        s = Search(example())
        self.groups = list(capture([("case","dev","青石桥",s,None,{"e1":.7})]))
        self.labels = {token(g,r):[0,""] for g in self.groups for r in g["rows"]}

    def test_missing(self):
        validate(self.groups,self.labels)
        self.assertIsNone(self.groups[0]["stats"]["cosine"])
        self.assertEqual(metrics([(None,True),(.3,False)]),[1,0,None,None])

    def test_single(self):
        self.assertIsNone(self.groups[1]["stats"]["cosine"]["gap"])
        self.assertIsNone(summary([1e-12,0])["relative"])

    def test_ties(self):
        self.assertEqual(metrics([(1,True),(1,False)]),[2,1,.5,.5])
        self.assertEqual(summary([.6,.6])["relative"],0)

    def test_empty_negative(self):
        d = report(self.groups,self.labels)
        self.assertIsNone(d["E"]["cosine"]["1"][2])
        row = next(scan([(.7,0),(None,2)],[.7]))
        self.assertEqual(row["fhr"],1)
        self.assertIsNone(row["flr"])

    def test_invalid(self):
        self.groups[1]["rows"][0]["cosine"] = float("nan")
        with self.assertRaises(ValueError):
            validate(self.groups,self.labels)

    def test_duplicate(self):
        g = self.groups[1]
        g["rows"].append(g["rows"][0])
        with self.assertRaises(ValueError):
            validate(self.groups,self.labels)

    def test_binding(self):
        key = next(iter(self.labels))
        self.labels[key] = [1," "]
        with self.assertRaises(ValueError):
            validate(self.groups,self.labels)
        self.labels["other"] = self.labels.pop(key)
        with self.assertRaises(ValueError):
            validate(self.groups,self.labels)
