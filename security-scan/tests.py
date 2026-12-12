import importlib.machinery, importlib.util, unittest, os
loader = importlib.machinery.SourceFileLoader("ss", os.path.join(os.path.dirname(__file__), "security-scan"))
ss = importlib.util.module_from_spec(importlib.util.spec_from_loader("ss", loader)); loader.exec_module(ss)

XML = """<nmaprun><host><status state="up"/><address addr="10.0.0.5" addrtype="ipv4"/>
<hostnames><hostname name="a.lan"/></hostnames><ports>
<port protocol="tcp" portid="22"><state state="open"/><service name="ssh" product="OpenSSH" version="9.2"/></port>
<port protocol="tcp" portid="23"><state state="closed"/></port></ports></host>
<host><status state="down"/><address addr="10.0.0.6" addrtype="ipv4"/></host></nmaprun>"""

class T(unittest.TestCase):
    def test_nmap(self):
        h = ss.parse_nmap(XML)
        self.assertEqual(list(h), ["10.0.0.5"])
        self.assertEqual(h["10.0.0.5"]["ports"], {"22/tcp": "ssh OpenSSH 9.2"})
    def test_trivy_never_keeps_secret_text(self):
        rep = {"Results": [{"Target": "x/.env", "Secrets": [{"RuleID": "aws", "Title": "AWS key", "StartLine": 3,
               "Severity": "CRITICAL", "Match": "AKIASECRET"}]}]}
        self.assertNotIn("AKIASECRET", str(ss.trivy_findings(rep, "code")))
    def test_diff_first_run_has_nothing_new(self):
        self.assertEqual(ss.diff(None, {"a": 1}), ([], []))
        self.assertEqual(ss.diff({"a": 1}, {"b": 1}), (["b"], ["a"]))

unittest.main() if __name__ == "__main__" else None
