import hmac
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from factloom import Fact, Source, augment, dedupe, extract, chat_model
from factloom.app import create_app
from factloom.payments import Billing


def claim(**fields):
    data = dict(scope="Лист P8", subject="Лист P8", predicate="continuous_runtime",
                value="8", unit="ч", condition="эко",
                source=Source(title="Учебный пример", locator="§ 2", license="MIT"))
    return Fact(**(data | fields))


class Facts(unittest.TestCase):
    def test_duplicates(self):
        a = claim()
        b = claim(unit="мин", value="480,00", source=Source(title="Другой", locator="§ 8"),
                  scope=" ЛИСТ   P8  ", predicate="Время непрерывной работы")
        self.assertEqual(a.id, b.id)
        self.assertEqual(list(dedupe([a, b])), [a])

    def test_distinctions(self):
        for other in (claim(condition="глава 5"), claim(scope="Лист P9"), claim(value="7")):
            self.assertNotEqual(other.id, claim().id)
        self.assertNotEqual(claim(unit="MW").id, claim(unit="mW").id)

    def test_extract(self):
        def generate(messages):
            return {"facts":[dict(subject="Лист",predicate="цвет",value="зелёный",evidence="зелёный")]}
        f, = extract("Лист зелёный", claim().source, "роман", generate, "глава 5")
        self.assertEqual(f.condition, "глава 5")
        self.assertEqual(len(f.evidence_sha256),64)
        self.assertNotIn("evidence", f.model_dump())
        with self.assertRaises(ValueError):
            list(extract("Лист синий", claim().source, "роман", generate))

    def test_model_adapter(self):
        res = httpx.Response(200,request=httpx.Request("POST","http://localhost"),
                             json={"choices":[{"message":{"content":'{"facts":[]}'}}]})
        with patch("factloom.core.httpx.post", return_value=res) as post:
            self.assertEqual(list(extract("ABC",claim().source,"ABC",
                                          chat_model("http://localhost:11434/v1","test"))),[])
            self.assertEqual(post.call_args.args[0],"http://localhost:11434/v1/chat/completions")

    def test_training(self):
        rows = list(augment([claim(), claim()]))
        self.assertEqual(len(rows),4)
        self.assertIn("28800", rows[-1]["messages"][1]["content"])


class ExchangeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        billing = Billing("sk_test_mock","whsec_mock","http://localhost:8000",500,1000)
        self.app = create_app(Path(tmp.name)/"test.db",billing)
        self.c = TestClient(self.app)
        self.store = self.app.state.store
        self.a, self.b = self.register(), self.register()

    def register(self):
        token = self.c.post("/v1/register").json()["token"]
        return {"Authorization": "Bearer " + token}

    def submit(self, who, f, rights=True):
        return self.c.post("/v1/submit",headers=who,
                           json=dict(rights_confirmed=rights, facts=[f.model_dump()]))

    def balance(self,who):
        return self.c.get("/v1/account",headers=who).json()["balance"]

    def test_access(self):
        self.assertEqual(self.c.get("/v1/account").status_code,401)
        self.assertEqual(self.submit(self.a,claim(),False).status_code,422)
        self.assertEqual(self.submit(self.a,claim(source=Source(title="T",locator="1"))).status_code,422)

    def test_review(self):
        f = claim()
        self.assertEqual(self.submit(self.a,f).json()[0]["status"],"pending")
        self.assertEqual(self.submit(self.b,claim(value="480",unit="мин")).json()[0]["status"],"duplicate")
        self.assertEqual(self.balance(self.a),0)
        self.assertTrue(self.store.review(f.id,True))
        self.assertFalse(self.store.review(f.id,True))
        self.assertEqual(self.balance(self.a),1)
        self.assertEqual(self.balance(self.b),0)
        self.assertFalse(self.c.post("/v1/download",headers=self.a,json={}).json()["facts"])
        other=claim(value="9")
        self.submit(self.b,other)
        self.assertEqual(next(self.store.pending())["same_slot"][0]["id"],f.id)
        self.store.review(other.id,False)
        self.assertEqual(self.balance(self.b),0)

    def test_concurrent_spend_and_recovery(self):
        for who,n in [(self.a,"1"),(self.b,"2"),(self.b,"3")]:
            f=claim(value=n)
            self.submit(who,f)
            self.store.review(f.id,True)
        uid=self.store.identify(self.a["Authorization"][7:])
        with ThreadPoolExecutor(5) as pool:
            batches=list(pool.map(lambda _: self.store.download(uid,10),range(5)))
        self.assertEqual(sum(len(x["facts"]) for x in batches),1)
        self.assertEqual(self.balance(self.a),0)
        self.assertEqual(len(self.c.post("/v1/download",headers=self.a,json={"history":True}).json()["facts"]),1)
        self.assertEqual(self.balance(self.a),0)

    def checkout(self):
        res=httpx.Response(200,request=httpx.Request("POST","https://api.stripe.com"),
                           json={"id":"cs_test","url":"https://checkout.stripe.com/test"})
        with patch("factloom.payments.httpx.post",return_value=res):
            self.assertEqual(self.c.post("/v1/checkout",headers=self.a).status_code,200)

    def event(self,age=0,key=b"whsec_mock",event="checkout.session.completed",**changes):
        session=dict(id="cs_test",mode="payment",currency="usd",amount_total=500,
                     payment_status="paid",client_reference_id="1") | changes
        raw=json.dumps(dict(type=event,livemode=False,data=dict(object=session))).encode()
        t=str(int(time.time())-age)
        sig=hmac.digest(key,t.encode()+b"."+raw,"sha256").hex()
        return self.c.post("/v1/webhook",content=raw,headers={"Stripe-Signature":f"t={t},v1={sig}"})

    def test_payment_replays(self):
        self.checkout()
        self.assertFalse(self.event(payment_status="unpaid").json()["credited"])
        self.assertTrue(self.event(event="checkout.session.async_payment_succeeded").json()["credited"])
        self.assertFalse(self.event().json()["credited"])
        self.assertEqual(self.balance(self.a),1000)
        self.assertEqual(self.balance(self.b),0)

    def test_invalid_payments(self):
        self.checkout()
        for kwargs in (dict(age=500),dict(key=b"wrong"),dict(amount_total=50),dict(client_reference_id="2")):
            self.assertEqual(self.event(**kwargs).status_code,400)
        self.assertEqual(self.balance(self.a),0)
