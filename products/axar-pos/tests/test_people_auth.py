from test_auth import world, settings, MGR_PW  # noqa: F401

P="/api/v1/admin/people"

# Actual server-auth check: only owner can see identifiable compensation.
def test_owner_only_payroll_permissions(world):
    w=world; owner=w.admin()
    loc=w.ids[("t-a","L1")]
    manager=w.staff(owner,"People manager",[("manager",loc)],"8123")
    result=owner.put(f"/api/v1/admin/staff/{manager}/credentials",
              {"login":"people-manager","password":MGR_PW}).json()
    mgr=w.admin(login="people-manager",password=MGR_PW,secret=result["totp_secret"])
    assert owner.get(P+"/terms").status_code==200
    assert mgr.get(P+"/terms").status_code==403
    assert mgr.get(P+"/day-result").status_code==403
