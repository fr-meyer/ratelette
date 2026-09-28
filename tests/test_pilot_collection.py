import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_collection import (
    GcpPilotEvidenceCollector, PilotCollectionError, _NoRedirect, _PinnedPriceLabsClient,
    MAX_BYTES, PL_ORIGIN, NS_ENDPOINT, _digest,
)

DAY = "2026-11-21"
TEST_CREDENTIAL = "PRIVATE_TEST_CREDENTIAL"

HELPER = """
import json, os, pathlib, sys, time
from datetime import datetime, timezone
assert sys.argv[1:3] == ["pilot-evidence", "get_calendar_ari"]
assert os.environ["RATELETTE_NOWISTAY_MCP_SERVER"] == "ratelette-nowistay-readonly"
args = json.loads(sys.argv[3]);output = pathlib.Path(sys.argv[4])
with (pathlib.Path.cwd() / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
mode = os.environ.get("COLLECTION_TEST_MODE", "")
if mode == "sleep": time.sleep(3)
if mode == "fail":
    print("PRIVATE_PROVIDER_DETAIL", file=sys.stderr)
    sys.exit(1)
stamp = datetime.now(timezone.utc).isoformat()
receipt = {"provider":"nowistay","endpoint":"https://api.nowistay.com/mcp",
    "server":"ratelette-nowistay-readonly","tool":"get_calendar_ari","params":args,
    "mode":"read-only","writes_enabled":False,"origin_policy":"pinned-mcp-configuration",
    "started_at":stamp,"completed_at":stamp}
response = {"property_id":args["property_id"],"start_date":args["start_date"],
    "end_date":args["end_date"],"days":[{"date":args["start_date"],"price":"180","currency":"EUR",
    "available":True,"min_stay":2}]}
if mode == "wrong-origin": receipt["endpoint"] = "https://untrusted.example/mcp"
if mode == "wrong-scope": receipt["params"] = {**args,"property_id":42}
if mode == "wrong-tool": receipt["tool"] = "list_bookings"
if mode == "wrong-server": receipt["server"] = "nowistay"
if mode == "write-flag": receipt["writes_enabled"] = True
if mode == "future": receipt["completed_at"] = "2099-01-01T00:00:00+00:00"
if mode == "old": receipt["started_at"] = "2001-01-01T00:00:00+00:00"
if mode == "naive": receipt["completed_at"] = stamp.split("+")[0]
if mode == "wrong-date": response["days"][0]["date"] = "2026-11-22"
if mode == "duplicate-date": response["days"] *= 2
if mode == "wrong-currency": response["days"][0]["currency"] = "USD"
if mode == "invalid-error-flag": response["isError"] = 1
if mode == "tool-error": response = {"isError":True,"content":[{"text":"PRIVATE_PROVIDER_DETAIL"}]}
if mode == "secret": response["days"][0]["session_token"] = "PRIVATE_PROVIDER_DETAIL"
if mode == "secret-text": response = {"content":[{"type":"text","text":json.dumps({"access_key":"PRIVATE_PROVIDER_DETAIL"})}]}
if mode == "root-bookings": response["bookings"] = [{"guest":"PRIVATE_PROVIDER_DETAIL"}]
if mode == "root-messages": response["messages"] = [{"text":"PRIVATE_PROVIDER_DETAIL"}]
if mode == "root-properties": response["properties"] = [{"property_id":42}]
if mode == "body-property": response["property_id"] = 42
if mode == "body-date": response["end_date"] = "2026-11-22"
if mode == "row-property": response["days"][0]["property_id"] = 42
if mode == "row-guest": response["days"][0]["guest_name"] = "PRIVATE_PROVIDER_DETAIL"
if mode == "row-nested": response["days"][0]["max_stay"] = {"guest":"PRIVATE_PROVIDER_DETAIL"}
if mode == "row-private-scalar": response["days"][0]["is_restricted"] = "PRIVATE_PROVIDER_DETAIL"
if mode == "row-private-reason": response["days"][0]["restriction_reasons"] = ["PRIVATE_PROVIDER_DETAIL"]
if mode == "row-private-status": response["days"][0]["status"] = "PRIVATE_PROVIDER_DETAIL"
if mode == "mcp-root-extra":
    response = {"structuredContent":response,"messages":["PRIVATE_PROVIDER_DETAIL"]}
if mode == "mcp-body-extra":
    response["bookings"] = [{"guest":"PRIVATE_PROVIDER_DETAIL"}]
    response = {"structuredContent":response}
if mode == "mcp-disagrees":
    other=json.loads(json.dumps(response));other["days"][0]["price"]="190"
    response={"structuredContent":response,"content":[{"type":"text","text":json.dumps(other)}]}
if mode == "mcp-extra-block":
    response={"structuredContent":response,"content":[{"type":"text","text":json.dumps(response)},
        {"type":"text","text":"PRIVATE_PROVIDER_DETAIL"}]}
if mode == "mcp-annotation":
    response={"structuredContent":response,"content":[{"type":"text","text":json.dumps(response),
        "annotations":{"guest":"PRIVATE_PROVIDER_DETAIL"}}]}
if mode == "mcp-ari":
    response["days"][0]={"date":args["start_date"],"availability":1,"total_inventory":1,
        "rate":180,"min_stay":2,"max_stay":0,"stop_sell":False,"closed_to_arrival":False,
        "closed_to_departure":False,"is_restricted":False,"restriction_reasons":[]}
    response={"structuredContent":response,"content":[{"type":"text","text":json.dumps(response)}],"isError":False}
packet = {"schema_version":"ratelette.nowistay.pilot_read/v1","provenance":receipt,"response":response}
if mode == "extra": packet["untrusted"] = True
raw = json.dumps(packet)
if mode == "malformed": raw = "{"
if mode == "duplicate-key": raw = '{"response":{},"response":{}}'
if mode == "oversize": raw = "x" * 2000000
if mode in ("symlink","hardlink"):
    other=output.parent/"other.json";other.write_text(raw);other.chmod(0o600)
    if mode == "symlink": output.symlink_to(other)
    else: os.link(other,output)
else:
    output.write_text(raw);output.chmod(0o644 if mode == "shared" else 0o600)
"""


class Response(io.BytesIO):
    def __init__(self, data, url, *, status=200, content_type="application/json"):
        super().__init__(data)
        self.url, self.status = url, status
        self.headers = {"Content-Type":content_type}
    def geturl(self):
        return self.url


class Opener:
    def __init__(self):
        self.calls=[]
        self.responses = {
            "/listings/demo": {"id":"demo","pms":"channex","currency":"EUR"},
            "/listing_prices": {"data":[{"id":"demo","pms":"channex","prices":[
                {"date":DAY,"price":"190","currency":"EUR"},
                {"date":"2026-11-22","price":"200","currency":"EUR"}]}]},
            "/listings/demo/overrides": {"overrides":[{"date":DAY,"min_price":130,
                "min_price_type":"fixed","max_price":305,"max_price_type":"fixed"}]},
        }
        self.status=200;self.content_type="application/json";self.foreign_url=False
        self.raw=None;self.error=None;self.before_open=None
    def open(self, request, timeout):
        from urllib.parse import urlparse
        self.calls.append({"url":request.full_url,"method":request.method,
            "body":None if request.data is None else json.loads(request.data),"timeout":timeout})
        if self.before_open: self.before_open()
        if self.error: raise self.error
        payload=self.responses[urlparse(request.full_url).path.removeprefix("/v1")]
        raw=self.raw if self.raw is not None else json.dumps(payload).encode()
        url="https://untrusted.example/" if self.foreign_url else request.full_url
        return Response(raw,url,status=self.status,content_type=self.content_type)


class PilotCollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);(self.root/"scripts").mkdir()
        (self.root/"scripts/openclaw-nowistay-readonly-call.mjs").write_text(HELPER)
        self.options=dict(credentials=PriceLabsCredentials(TEST_CREDENTIAL),listing_id="demo",pms="channex",
            property_id="987654",repo_root=self.root,currency="EUR",node_binary=sys.executable)
        self.collector=GcpPilotEvidenceCollector(**self.options)
        self.opener=Opener()
        self.patcher=patch("ratelette.pilot_collection.urllib.request.build_opener",return_value=self.opener)
        self.patcher.start();self.addCleanup(self.patcher.stop)

    def collect(self, phase="before"):
        return self.collector.collect(stay_date=DAY,phase=phase)

    def test_exact_read_routes_and_scopes_produce_frozen_evidence(self):
        result=self.collect();packet=result.as_dict()
        self.assertEqual([call["method"] for call in self.opener.calls],["GET","POST","GET"])
        self.assertEqual(self.opener.calls[1]["body"],{"listings":[{"pms":"channex","id":"demo"}]})
        self.assertEqual(self.opener.calls[2]["url"],PL_ORIGIN+"/listings/demo/overrides?pms=channex")
        self.assertEqual(packet["scope"]["stay_date"],DAY)
        self.assertEqual(packet["pricelabs_state"]["summary"]["items"],1)
        self.assertEqual(len(packet["pricelabs_state"]["items"]),1)
        self.assertEqual(len(packet["source_snapshots"]["pricelabs"]["listing_prices"]["data"][0]["prices"]),2)
        for provider in ("pricelabs","nowistay"):
            self.assertEqual(packet["snapshot_hashes"][provider],_digest(packet["source_snapshots"][provider]))
        self.assertEqual(packet["override_state"]["observed_at"],packet["provenance"]["pricelabs"][-1]["completed_at"])
        self.assertGreaterEqual(packet["override_state"]["observed_at"],packet["pricelabs_state"]["observed_at"])
        self.assertNotIn(TEST_CREDENTIAL,json.dumps(packet))
        packet["source_snapshots"]["nowistay"]["days"][0]["price"]="999"
        self.assertEqual(result.as_dict()["source_snapshots"]["nowistay"]["days"][0]["price"],"180")
        self.assertEqual(len(result.record_hash),64)
        for key in ("writes_enabled","provider_writes_enabled","source_authentication_proven",
                    "live_pilot_complete","automatic_retry_allowed","rollback_authorized","automation_ready"):
            self.assertIs(result.as_dict()[key],False)

    def test_extra_override_and_price_controls_are_preserved_without_certification(self):
        self.opener.responses["/listings/demo/overrides"]["overrides"][0]["min_stay"]=4
        self.opener.responses["/listing_prices"]["data"][0]["prices"][0]["update_children"]=False
        packet=self.collect("after").as_dict()
        self.assertEqual(packet["override_state"]["overrides"][0]["min_stay"],4)
        self.assertIs(packet["override_state"]["listing_price_row"]["update_children"],False)
        self.assertFalse(packet["live_pilot_complete"])

    def test_bad_date_or_phase_cannot_invoke_a_provider(self):
        for day,phase in (("2026-02-30","before"),("2026-11-21T00:00Z","before"),
                          (DAY,"execute"),(None,"after"),(DAY,None)):
            with self.subTest(day=day,phase=phase),self.assertRaises(PilotCollectionError):
                self.collector.collect(stay_date=day,phase=phase)
        self.assertFalse((self.root/"calls.jsonl").exists())
        self.assertEqual(self.opener.calls,[])

    def test_invalid_configuration_is_redacted(self):
        for changes in ({"timeout_seconds":float("nan")},{"timeout_seconds":True},
                        {"timeout_seconds":0},{"timeout_seconds":121},{"currency":"eur"},
                        {"property_id":"0987654"},{"property_id":"0"},{"listing_id":"x\n"},
                        {"credentials":PriceLabsCredentials("PRIVATE\nDETAIL")}):
            with self.subTest(changes=list(changes)),self.assertRaisesRegex(PilotCollectionError,"^invalid-configuration$"):
                GcpPilotEvidenceCollector(**{**self.options,**changes})

    def test_nowistay_provenance_scope_and_clocks_are_checked_before_pricelabs_reads(self):
        for mode in ("wrong-origin","wrong-scope","wrong-tool","wrong-server","write-flag",
                     "future","old","naive","extra"):
            with self.subTest(mode=mode),patch.dict(os.environ,{"COLLECTION_TEST_MODE":mode}):
                with self.assertRaises(PilotCollectionError):self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_nowistay_bad_rows_or_tool_errors_block_collection_without_private_details(self):
        for mode in ("wrong-date","duplicate-date","wrong-currency","tool-error","invalid-error-flag","fail"):
            with self.subTest(mode=mode),patch.dict(os.environ,{"COLLECTION_TEST_MODE":mode}):
                with self.assertRaises(PilotCollectionError) as error:self.collect()
                self.assertNotIn("PRIVATE_PROVIDER",str(error.exception))
        self.assertEqual(self.opener.calls,[])

    def test_nowistay_malformed_oversized_or_shared_files_are_refused(self):
        for mode in ("malformed","duplicate-key","oversize","shared","symlink","hardlink"):
            with self.subTest(mode=mode),patch.dict(os.environ,{"COLLECTION_TEST_MODE":mode}):
                with self.assertRaises(PilotCollectionError):self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_nowistay_nested_credentials_and_json_text_credentials_are_refused(self):
        for mode in ("secret","secret-text"):
            with self.subTest(mode=mode),patch.dict(os.environ,{"COLLECTION_TEST_MODE":mode}):
                with self.assertRaisesRegex(PilotCollectionError,"^invalid-evidence$"):self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_valid_row_plus_private_or_out_of_scope_raw_data_is_rejected(self):
        for mode in ("root-bookings","root-messages","root-properties","body-property",
                     "body-date","row-property","row-guest","row-nested",
                     "row-private-scalar","row-private-reason","row-private-status"):
            with self.subTest(mode=mode),patch.dict(os.environ,{"COLLECTION_TEST_MODE":mode}):
                with self.assertRaisesRegex(PilotCollectionError,"^nowistay-raw-scope-invalid$"):
                    self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_mcp_ignored_siblings_mismatched_bodies_and_extra_blocks_are_rejected(self):
        for mode in ("mcp-root-extra","mcp-body-extra","mcp-disagrees","mcp-extra-block","mcp-annotation"):
            with self.subTest(mode=mode),patch.dict(os.environ,{"COLLECTION_TEST_MODE":mode}):
                with self.assertRaisesRegex(PilotCollectionError,"^nowistay-raw-scope-invalid$"):
                    self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_observed_mcp_ari_shape_preserves_matching_raw_representations(self):
        with patch.dict(os.environ,{"COLLECTION_TEST_MODE":"mcp-ari"}):
            packet=self.collect().as_dict()
        raw=packet["source_snapshots"]["nowistay"]
        self.assertEqual(json.loads(raw["content"][0]["text"]),raw["structuredContent"])
        self.assertEqual(raw["structuredContent"]["property_id"],987654)
        self.assertEqual(len(raw["structuredContent"]["days"]),1)
        self.assertIs(raw["structuredContent"]["days"][0]["closed_to_arrival"],False)
        self.assertFalse(packet["source_authentication_proven"])
        self.assertEqual(len(self.opener.calls),3)

    def test_helper_timeout_is_bounded_and_redacted(self):
        self.collector=GcpPilotEvidenceCollector(**{**self.options,"timeout_seconds":0.05})
        with patch.dict(os.environ,{"COLLECTION_TEST_MODE":"sleep"}):
            with self.assertRaises(PilotCollectionError):self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_missing_helper_blocks_collection(self):
        (self.root/"scripts/openclaw-nowistay-readonly-call.mjs").unlink()
        with self.assertRaisesRegex(PilotCollectionError,"^nowistay-helper-unavailable$"):self.collect()
        self.assertEqual(self.opener.calls,[])

    def test_forced_readonly_server_overrides_ambient_alias(self):
        with patch.dict(os.environ,{"RATELETTE_NOWISTAY_MCP_SERVER":"untrusted"}):
            self.collect()
        self.assertEqual(len(self.opener.calls),3)

    def test_pricelabs_foreign_response_origin_is_refused(self):
        self.opener.foreign_url=True
        with self.assertRaisesRegex(PilotCollectionError,"^provider-response-invalid$"):self.collect()
        self.assertEqual(len(self.opener.calls),1)

    def test_pricelabs_partial_status_or_non_json_response_is_refused(self):
        for status,content in ((206,"application/json"),(202,"application/json"),(200,"text/html")):
            self.opener.status,self.opener.content_type=status,content
            with self.subTest(status=status,content=content),self.assertRaises(PilotCollectionError):self.collect()

    def test_pricelabs_response_size_duplicate_keys_and_nonfinite_values_are_refused(self):
        for raw in (b"x"*(MAX_BYTES+1),b'{"id":1,"id":2}',b'{"price":NaN}',b"invalid"):
            self.opener.raw=raw
            with self.subTest(size=len(raw)),self.assertRaises(PilotCollectionError):self.collect()

    def test_pricelabs_credentials_in_response_are_refused(self):
        for key in ("token","X-Auth-Token","aws_secret_access_key","PasswordHash"):
            self.opener.responses["/listings/demo"]["details"]=[{key:"PRIVATE_PROVIDER_DETAIL"}]
            with self.subTest(key=key),self.assertRaisesRegex(PilotCollectionError,"^invalid-evidence$"):self.collect()

    def test_pricelabs_http_or_configuration_failure_never_exposes_body_or_paths(self):
        self.opener.error=OSError("PRIVATE_PROVIDER_DETAIL")
        with self.assertRaisesRegex(PilotCollectionError,"^provider-read-unavailable$"):self.collect()
        from urllib.error import HTTPError
        private_body=io.BytesIO(b"PRIVATE_PROVIDER_DETAIL")
        self.opener.error=HTTPError(PL_ORIGIN,403,"PRIVATE_PROVIDER_DETAIL",{},private_body)
        with self.assertRaisesRegex(PilotCollectionError,"^provider-read-unavailable$"):self.collect()
        self.assertTrue(private_body.closed)
        self.opener.error=None
        with patch("ratelette.pilot_collection.ssl.create_default_context",
                   side_effect=OSError("PRIVATE_CERTIFICATE_PATH")):
            with self.assertRaisesRegex(PilotCollectionError,"^collection-unavailable$"):self.collect()

    def test_pricelabs_cross_listing_payload_is_rejected(self):
        self.opener.responses["/listing_prices"]["data"][0]["id"]="other"
        with self.assertRaisesRegex(PilotCollectionError,"^pricelabs-raw-scope-invalid$"):self.collect()

    def test_listing_detail_foreign_ids_siblings_and_unsupported_data_are_refused(self):
        valid=copy.deepcopy(self.opener.responses["/listings/demo"])
        variants=[
            {**valid,"id":"other"}, {**valid,"pms":"other"}, {**valid,"listing_id":"other"},
            {**valid,"property_id":42}, {"listings":[valid,{**valid,"id":"other"}]},
            {"listings":[valid],"bookings":[{"guest":"PRIVATE_PROVIDER_DETAIL"}]},
            {**valid,"properties":[{"id":"other"}]}, {**valid,"notes":{"listing_id":"other"}},
        ]
        for payload in variants:
            self.opener.responses["/listings/demo"]=payload
            with self.subTest(keys=list(payload)),self.assertRaisesRegex(PilotCollectionError,"^pricelabs-raw-scope-invalid$"):
                self.collect()

    def test_overrides_foreign_markers_and_ignored_sibling_rows_are_refused(self):
        valid=copy.deepcopy(self.opener.responses["/listings/demo/overrides"])
        variants=[
            {**valid,"id":"other"}, {**valid,"listing_id":"other"}, {**valid,"pms":"other"},
            {**valid,"property_id":42}, {**valid,"data":[{"id":"other"}]},
            {**valid,"bookings":[{"guest":"PRIVATE_PROVIDER_DETAIL"}]},
        ]
        for field,value in (("listing_id","other"),("listingId","other"),("id","other"),("pms","other"),("property_id",42)):
            other={**valid["overrides"][0],"date":"2026-11-22",field:value}
            variants.append({"overrides":valid["overrides"]+[other]})
        for payload in variants:
            self.opener.responses["/listings/demo/overrides"]=payload
            with self.subTest(keys=list(payload)),self.assertRaisesRegex(PilotCollectionError,"^pricelabs-raw-scope-invalid$"):
                self.collect()

    def test_price_groups_or_unknown_controls_are_refused_without_filtering(self):
        valid=copy.deepcopy(self.opener.responses)
        variants=[
            ("listing_prices",{**valid["/listing_prices"],"bookings":[]}),
            ("listing_prices",{"data":[{**valid["/listing_prices"]["data"][0],"data":[]}]}),
        ]
        for field,value in (("listing_id","other"),("pms","other"),("property_id",42),("unreviewed_control",True)):
            payload=copy.deepcopy(valid["/listing_prices"])
            payload["data"][0]["prices"][1][field]=value
            variants.append(("listing_prices",payload))
        payload=copy.deepcopy(valid["/listings/demo/overrides"])
        payload["overrides"][0]["unreviewed_control"]=True
        variants.append(("listings/demo/overrides",payload))
        for route,payload in variants:
            self.opener.responses=copy.deepcopy(valid)
            self.opener.responses["/"+route]=payload
            with self.subTest(route=route),self.assertRaisesRegex(PilotCollectionError,"^pricelabs-raw-scope-invalid$"):
                self.collect()

    def test_observed_pricelabs_container_shapes_are_scoped_and_preserved(self):
        detail=self.opener.responses["/listings/demo"]
        detail.update(name="Synthetic property",tags=["synthetic"],notes=None,base=180)
        self.opener.responses["/listings/demo"]={"listings":[detail]}
        group=self.opener.responses["/listing_prices"]["data"][0]
        group["data"]=group.pop("prices");group["currency"]="EUR"
        group["group"]="Synthetic group";group["last_refreshed_at"]="2026-09-27T00:00:00Z"
        self.opener.responses["/listing_prices"]=[group]
        self.opener.responses["/listings/demo/overrides"]["listing_id"]="demo"
        self.opener.responses["/listings/demo/overrides"]["pms"]="channex"
        packet=self.collect().as_dict()
        raw=packet["source_snapshots"]["pricelabs"]
        self.assertEqual(raw["listing_detail"],self.opener.responses["/listings/demo"])
        self.assertEqual(raw["listing_prices"],[group])
        self.assertEqual(len(raw["listing_prices"][0]["data"]),2)
        self.assertEqual(packet["override_state"]["overrides"],raw["overrides"]["overrides"])
        self.assertFalse(packet["live_pilot_complete"])

    def test_pricelabs_missing_or_duplicate_dates_and_overrides_are_rejected(self):
        for kind in ("missing-price","duplicate-price","missing-override","duplicate-override"):
            original=copy.deepcopy(self.opener.responses)
            if kind=="missing-price":self.opener.responses["/listing_prices"]["data"][0]["prices"]=original["/listing_prices"]["data"][0]["prices"][1:]
            if kind=="duplicate-price":self.opener.responses["/listing_prices"]["data"][0]["prices"]*=2
            if kind=="missing-override":self.opener.responses["/listings/demo/overrides"]["overrides"]=[]
            if kind=="duplicate-override":self.opener.responses["/listings/demo/overrides"]["overrides"]*=2
            with self.subTest(kind=kind),self.assertRaises(PilotCollectionError):self.collect()
            self.opener.responses=original

    def test_concurrent_collection_is_busy_without_second_provider_cycle(self):
        started,release=threading.Event(),threading.Event()
        self.opener.before_open=lambda:(started.set(),release.wait(5))
        result=[]
        def first():
            try:result.append(self.collect())
            except Exception as error:result.append(error)
        thread=threading.Thread(target=first);thread.start()
        try:
            self.assertTrue(started.wait(5))
            with self.assertRaisesRegex(PilotCollectionError,"^collection-busy$"):self.collect()
        finally:
            release.set();thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(result),1)
        self.assertFalse(isinstance(result[0],Exception))
        self.assertEqual(len(self.opener.calls),3)
        self.assertEqual(len((self.root/"calls.jsonl").read_text().splitlines()),1)

    def test_redirect_policy_refuses_even_same_origin_redirects(self):
        for endpoint in (PL_ORIGIN+"/other","https://untrusted.example"):
            with self.subTest(endpoint=endpoint),self.assertRaisesRegex(PilotCollectionError,"^provider-redirect-refused$"):
                _NoRedirect().redirect_request(None,None,302,"redirect",{},endpoint)

    def test_scope_bound_price_client_refuses_writes_and_other_properties_before_network(self):
        client=_PinnedPriceLabsClient(PriceLabsCredentials(TEST_CREDENTIAL),listing_id="demo",pms="channex",timeout=10)
        for method,path,query,body in (
            ("GET","/listings/other",None,None),
            ("POST","/listings/demo/overrides",None,{"overrides":[]}),
            ("GET","/listings/demo/overrides",{"pms":"other"},None),
            ("POST","/listing_prices",None,{"listings":[{"pms":"channex","id":"other"}]})):
            with self.subTest(method=method,path=path),self.assertRaisesRegex(PilotCollectionError,"^provider-scope-mismatch$"):
                client.request(method,path,query=query,body=body)
        self.assertEqual(self.opener.calls,[])


class NowistayPilotPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.node_binary=shutil.which("node")
        if cls.node_binary is None:
            raise unittest.SkipTest("Node.js is required for Nowistay pilot policy tests")

    def run_node(self, code):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([self.node_binary,"--input-type=module","-e",code,
                               (root/"scripts/nowistay-pilot-evidence.mjs").as_uri()],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_runtime_response_is_capped_before_json_or_sse_consumption(self):
        self.run_node("""
import assert from "node:assert/strict";
const {boundedMcpFetch}=await import(process.argv[1]);
let produced=0,cancelled=false;
const body=new ReadableStream({
  pull(c){produced++;c.enqueue(new Uint8Array(65536));},
  cancel(){cancelled=true;}
},{highWaterMark:0});
const fetch=boundedMcpFetch(async()=>new Response(body));
const response=await fetch("https://test.invalid/mcp");
assert.equal(produced,0);
await assert.rejects(()=>response.json(),/pilot-read-response-too-large/);
assert.equal(cancelled,true);
assert.equal(produced,17);
let declaredReads=0,declaredCancelled=false;
const declared=new ReadableStream({
  pull(c){declaredReads++;c.enqueue(new Uint8Array(1));},
  cancel(){declaredCancelled=true;}
},{highWaterMark:0});
await assert.rejects(()=>boundedMcpFetch(async()=>new Response(declared,
  {headers:{"content-length":"1048577"}}))(),/pilot-read-response-too-large/);
assert.equal(declaredReads,0);assert.equal(declaredCancelled,true);
const small=await boundedMcpFetch(async()=>new Response('{"ok":true}'))();
assert.deepEqual(await small.json(),{ok:true});
let sseCancelled=false;
const sse=new ReadableStream({
  pull(c){c.enqueue(new TextEncoder().encode("data: "+ "x".repeat(64)+"\\n\\n"));},
  cancel(){sseCancelled=true;}
},{highWaterMark:0});
const sseResponse=await boundedMcpFetch(async()=>new Response(sse,
  {headers:{"content-type":"text/event-stream"}}),128)();
await assert.rejects(()=>sseResponse.text(),/pilot-read-response-too-large/);
assert.equal(sseCancelled,true);
""")

    def test_transport_hook_caps_sdk_parser_and_fails_closed_when_unavailable(self):
        self.run_node("""
import assert from "node:assert/strict";
const {capPilotTransport}=await import(process.argv[1]);
for(const transport of [null,{}, {_fetch:"unavailable"}])
  assert.throws(()=>capPilotTransport(transport),/pilot-transport-boundary-unavailable/);
let cancelled=false,reads=0;
const transport={_fetch:async()=>new Response(new ReadableStream({
  pull(c){reads++;c.enqueue(new Uint8Array(65536));},
  cancel(){cancelled=true;}
},{highWaterMark:0}))};
capPilotTransport(transport);
// Model the SDK's materializing parser through the actual capped transport slot.
const client={callTool:async()=>{const r=await transport._fetch("https://test.invalid/mcp");return r.json();}};
await assert.rejects(()=>client.callTool(),/pilot-read-response-too-large/);
assert.equal(cancelled,true);assert.equal(reads,17);
const frozen=Object.freeze({_fetch:async()=>new Response("{}")});
assert.throws(()=>capPilotTransport(frozen));
let wrappedCancelled=false,wrappedReads=0;
const wrapper={cleanupFetch:async()=>new Response(new ReadableStream({
  pull(c){wrappedReads++;c.enqueue(new Uint8Array(65536));},
  cancel(){wrappedCancelled=true;}
},{highWaterMark:0}))};
wrapper.transport={_fetch:(...args)=>wrapper.cleanupFetch(...args)};
capPilotTransport(wrapper);
const sdkResponse=await wrapper.transport._fetch("https://test.invalid/mcp");
await assert.rejects(()=>sdkResponse.json(),/pilot-read-response-too-large/);
assert.equal(wrappedCancelled,true);assert.equal(wrappedReads,17);
let independentReads=0,independentCancelled=false;
const changedWrapper={cleanupFetch:async()=>new Response("{}"),transport:{
  // Compatible properties, but deliberately no delegation to cleanupFetch.
  _fetch:async()=>new Response(new ReadableStream({
    pull(c){independentReads++;c.enqueue(new Uint8Array(65536));},
    cancel(){independentCancelled=true;}
  },{highWaterMark:0}))
}};
capPilotTransport(changedWrapper);
const independent=await changedWrapper.transport._fetch("https://test.invalid/mcp");
await assert.rejects(()=>independent.json(),/pilot-read-response-too-large/);
assert.equal(independentCancelled,true);assert.equal(independentReads,17);
for(const broken of [{cleanupFetch:async()=>{}},{cleanupFetch:async()=>{},transport:{}}])
  assert.throws(()=>capPilotTransport(broken),/pilot-transport-boundary-unavailable/);
""")

    def test_pure_node_policy_accepts_only_pinned_one_date_read_configuration(self):
        root=Path(__file__).resolve().parents[1]
        config={"url":NS_ENDPOINT,"transport":"streamable-http",
                "toolFilter":{"include":["list_properties","get_property","get_calendar_ari"]}}
        args={"property_id":987654,"start_date":DAY,"end_date":DAY}
        valid={"server":"ratelette-nowistay-readonly","config":config,"tool":"get_calendar_ari","args":args}
        cases=[valid]
        for changed in (
            {"server":"nowistay"},{"config":{**config,"url":"https://untrusted.example/mcp"}},
            {"config":{**config,"url":NS_ENDPOINT+"?x=1"}},
            {"config":{**config,"transport":"stdio"}},
            {"config":{**config,"toolFilter":{"include":["get_calendar_ari","send_message"]}}},
            {"config":{**config,"toolFilter":{"include":["get_property"]}}},
            {"tool":"list_bookings"},{"tool":"update_calendar"},
            {"args":{**args,"property_id":"987654"}},{"args":{**args,"property_id":0}},
            {"args":{**args,"property_id":1000000001}},
            {"args":{**args,"end_date":"2026-11-22"}},
            {"args":{**args,"start_date":"2026-02-30","end_date":"2026-02-30"}},
            {"args":{**args,"start_date":"0000-01-01","end_date":"0000-01-01"}},
            {"args":{**args,"extra":True}}):
            cases.append({**valid,**changed})
        code="""const mod = await import(process.argv[2]); const cases=JSON.parse(process.argv[1]);
const results=cases.map(c=>{try{mod.validatePilotRead(c.server,c.config,c.tool,c.args);return true;}catch{return false;}});
process.stdout.write(JSON.stringify(results));"""
        p=subprocess.run([self.node_binary,"--input-type=module","-e",code,json.dumps(cases),
                          (root/"scripts/nowistay-pilot-evidence.mjs").as_uri()],
                         capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout),[True]+[False]*(len(cases)-1))


if __name__=="__main__":
    unittest.main()
