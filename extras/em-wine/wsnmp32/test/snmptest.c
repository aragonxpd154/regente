/*
 * Teste da wsnmp32.dll livre: carrega a DLL e resolve as funcoes POR ORDINAL
 * (como o Em.exe faz) e testa GET, GETNEXT, SET, timeout, callback e traps.
 *
 * Uso (no Wine):  wine snmptest.exe <ip> [community-leitura] [community-escrita] [esperar-traps-seg]
 */
#include <windows.h>
#include <winsnmp.h>
#include <stdio.h>
#include <string.h>

#define F(ord, ret, name, args) typedef ret (WINAPI *t_##name) args; static t_##name p##name;
F(101, SNMPAPI_STATUS, SnmpSetTranslateMode, (smiUINT32))
F(103, SNMPAPI_STATUS, SnmpSetRetransmitMode, (smiUINT32))
F(105, SNMPAPI_STATUS, SnmpSetTimeout, (HSNMP_ENTITY, smiTIMETICKS))
F(107, SNMPAPI_STATUS, SnmpSetRetry, (HSNMP_ENTITY, smiUINT32))
F(106, SNMPAPI_STATUS, SnmpGetRetry, (HSNMP_ENTITY, smiLPUINT32, smiLPUINT32))
F(120, SNMPAPI_STATUS, SnmpGetVendorInfo, (smiLPVENDORINFO))
F(200, SNMPAPI_STATUS, SnmpStartup, (smiLPUINT32, smiLPUINT32, smiLPUINT32, smiLPUINT32, smiLPUINT32))
F(201, SNMPAPI_STATUS, SnmpCleanup, (void))
F(203, SNMPAPI_STATUS, SnmpClose, (HSNMP_SESSION))
F(204, SNMPAPI_STATUS, SnmpSendMsg, (HSNMP_SESSION, HSNMP_ENTITY, HSNMP_ENTITY, HSNMP_CONTEXT, HSNMP_PDU))
F(205, SNMPAPI_STATUS, SnmpRecvMsg, (HSNMP_SESSION, LPHSNMP_ENTITY, LPHSNMP_ENTITY, LPHSNMP_CONTEXT, LPHSNMP_PDU))
F(206, SNMPAPI_STATUS, SnmpRegister, (HSNMP_SESSION, HSNMP_ENTITY, HSNMP_ENTITY, HSNMP_CONTEXT, smiLPCOID, smiUINT32))
F(220, HSNMP_SESSION, SnmpCreateSession, (HWND, UINT, SNMPAPI_CALLBACK, LPVOID))
F(222, SNMPAPI_STATUS, SnmpCancelMsg, (HSNMP_SESSION, smiINT32))
F(300, HSNMP_ENTITY, SnmpStrToEntity, (HSNMP_SESSION, LPCSTR))
F(301, SNMPAPI_STATUS, SnmpEntityToStr, (HSNMP_ENTITY, smiUINT32, LPSTR))
F(302, SNMPAPI_STATUS, SnmpFreeEntity, (HSNMP_ENTITY))
F(320, SNMPAPI_STATUS, SnmpSetPort, (HSNMP_ENTITY, UINT))
F(400, HSNMP_CONTEXT, SnmpStrToContext, (HSNMP_SESSION, smiLPCOCTETS))
F(401, SNMPAPI_STATUS, SnmpContextToStr, (HSNMP_CONTEXT, smiLPOCTETS))
F(402, SNMPAPI_STATUS, SnmpFreeContext, (HSNMP_CONTEXT))
F(500, HSNMP_PDU, SnmpCreatePdu, (HSNMP_SESSION, smiINT, smiINT32, smiINT, smiINT, HSNMP_VBL))
F(501, SNMPAPI_STATUS, SnmpGetPduData, (HSNMP_PDU, smiLPINT, smiLPINT32, smiLPINT, smiLPINT, LPHSNMP_VBL))
F(504, SNMPAPI_STATUS, SnmpFreePdu, (HSNMP_PDU))
F(600, HSNMP_VBL, SnmpCreateVbl, (HSNMP_SESSION, smiLPCOID, smiLPCVALUE))
F(602, SNMPAPI_STATUS, SnmpFreeVbl, (HSNMP_VBL))
F(603, SNMPAPI_STATUS, SnmpCountVbl, (HSNMP_VBL))
F(604, SNMPAPI_STATUS, SnmpGetVb, (HSNMP_VBL, smiUINT32, smiLPOID, smiLPVALUE))
F(605, SNMPAPI_STATUS, SnmpSetVb, (HSNMP_VBL, smiUINT32, smiLPCOID, smiLPCVALUE))
F(900, SNMPAPI_STATUS, SnmpFreeDescriptor, (smiUINT32, smiLPOPAQUE))
F(903, SNMPAPI_STATUS, SnmpStrToOid, (LPCSTR, smiLPOID))
F(904, SNMPAPI_STATUS, SnmpOidToStr, (smiLPCOID, smiUINT32, LPSTR))
F(906, SNMPAPI_STATUS, SnmpOidCompare, (smiLPCOID, smiLPCOID, smiUINT32, smiLPINT))
F(999, SNMPAPI_STATUS, SnmpGetLastError, (HSNMP_SESSION))

#define WM_SNMP (WM_USER + 77)
static int g_fail;
static HWND g_wnd;
static HSNMP_SESSION g_sess;
static volatile LONG g_cb_count;

#define CHECK(cond, msg) do { if (cond) printf("  OK   %s\n", msg); else { printf("  FALHA %s\n", msg); g_fail++; } } while (0)

static void load(HMODULE m)
{
#define L(ord, name) p##name = (t_##name)GetProcAddress(m, MAKEINTRESOURCEA(ord)); if (!p##name) { printf("ordinal %d (%s) ausente\n", ord, #name); exit(2); }
    L(101, SnmpSetTranslateMode) L(103, SnmpSetRetransmitMode) L(105, SnmpSetTimeout) L(107, SnmpSetRetry)
    L(106, SnmpGetRetry) L(120, SnmpGetVendorInfo) L(200, SnmpStartup) L(201, SnmpCleanup) L(203, SnmpClose)
    L(204, SnmpSendMsg) L(205, SnmpRecvMsg) L(206, SnmpRegister) L(220, SnmpCreateSession) L(222, SnmpCancelMsg)
    L(300, SnmpStrToEntity) L(301, SnmpEntityToStr) L(302, SnmpFreeEntity) L(320, SnmpSetPort)
    L(400, SnmpStrToContext) L(401, SnmpContextToStr) L(402, SnmpFreeContext) L(500, SnmpCreatePdu)
    L(501, SnmpGetPduData) L(504, SnmpFreePdu) L(600, SnmpCreateVbl) L(602, SnmpFreeVbl) L(603, SnmpCountVbl)
    L(604, SnmpGetVb) L(605, SnmpSetVb) L(900, SnmpFreeDescriptor) L(903, SnmpStrToOid) L(904, SnmpOidToStr)
    L(906, SnmpOidCompare) L(999, SnmpGetLastError)
}

/* espera a notificacao da sessao; devolve wParam (0 = mensagem disponivel) */
static WPARAM wait_notif(DWORD ms, LPARAM *lp)
{
    DWORD end = GetTickCount() + ms;
    MSG msg;
    for (;;) {
        while (PeekMessageA(&msg, NULL, 0, 0, PM_REMOVE)) {
            if (msg.message == WM_SNMP) { if (lp) *lp = msg.lParam; return msg.wParam; }
            DispatchMessageA(&msg);
        }
        if ((LONG)(GetTickCount() - end) >= 0) return (WPARAM)-1;
        MsgWaitForMultipleObjects(0, NULL, FALSE, 50, QS_ALLINPUT);
    }
}

static void print_vbl(HSNMP_VBL vbl)
{
    int n = pSnmpCountVbl(vbl), i;
    for (i = 1; i <= n; i++) {
        smiOID name; smiVALUE v; char s[512];
        pSnmpGetVb(vbl, i, &name, &v);
        pSnmpOidToStr(&name, sizeof(s), s);
        printf("      %s = ", s);
        switch (v.syntax) {
        case SNMP_SYNTAX_OCTETS: printf("\"%.*s\"\n", (int)v.value.string.len, v.value.string.ptr); pSnmpFreeDescriptor(v.syntax, (smiLPOPAQUE)&v.value.string); break;
        case SNMP_SYNTAX_OID: { char o[512]; pSnmpOidToStr(&v.value.oid, sizeof(o), o); printf("OID %s\n", o); pSnmpFreeDescriptor(v.syntax, (smiLPOPAQUE)&v.value.oid); break; }
        case SNMP_SYNTAX_INT: printf("INT %ld\n", (long)v.value.sNumber); break;
        case SNMP_SYNTAX_IPADDR: printf("IP %d.%d.%d.%d\n", v.value.string.ptr[0], v.value.string.ptr[1], v.value.string.ptr[2], v.value.string.ptr[3]); pSnmpFreeDescriptor(v.syntax, (smiLPOPAQUE)&v.value.string); break;
        default: printf("tipo 0x%02x valor %u\n", (unsigned)v.syntax, (unsigned)v.value.uNumber); break;
        }
        pSnmpFreeDescriptor(SNMP_SYNTAX_OID, (smiLPOPAQUE)&name);
    }
}

/* faz uma requisicao e devolve o PDU de resposta (ou NULL) */
static HSNMP_PDU request(HSNMP_ENTITY ent, HSNMP_CONTEXT ctx, int type, const char *oidstr, smiLPCVALUE val, smiINT32 *reqid_out)
{
    smiOID oid; HSNMP_VBL vbl; HSNMP_PDU pdu, resp = NULL;
    smiINT32 reqid;
    WPARAM wp; LPARAM lp = 0;
    smiVALUE nullv; nullv.syntax = SNMP_SYNTAX_NULL;
    pSnmpStrToOid(oidstr, &oid);
    vbl = pSnmpCreateVbl(g_sess, &oid, val ? val : &nullv);
    pSnmpFreeDescriptor(SNMP_SYNTAX_OID, (smiLPOPAQUE)&oid);
    pdu = pSnmpCreatePdu(g_sess, type, 0, 0, 0, vbl);
    pSnmpGetPduData(pdu, NULL, &reqid, NULL, NULL, NULL);
    if (reqid_out) *reqid_out = reqid;
    if (pSnmpSendMsg(g_sess, NULL, ent, ctx, pdu) != SNMPAPI_SUCCESS) printf("  SendMsg falhou: %u\n", (unsigned)pSnmpGetLastError(g_sess));
    pSnmpFreePdu(pdu);
    pSnmpFreeVbl(vbl);
    wp = wait_notif(15000, &lp);
    if (wp == 0) {
        HSNMP_ENTITY s, d; HSNMP_CONTEXT c;
        if (pSnmpRecvMsg(g_sess, &s, &d, &c, &resp) == SNMPAPI_SUCCESS) {
            smiINT32 rid; pSnmpGetPduData(resp, NULL, &rid, NULL, NULL, NULL);
            if (rid != reqid) printf("  reqid diferente: %ld != %ld\n", (long)rid, (long)reqid);
            pSnmpFreeEntity(s); pSnmpFreeEntity(d); pSnmpFreeContext(c);
        }
    } else if (wp != (WPARAM)-1) {
        printf("  notificacao de erro wParam=%u lParam(reqid)=%ld\n", (unsigned)wp, (long)lp);
        if (reqid_out) *reqid_out = (smiINT32)wp == SNMPAPI_TL_TIMEOUT ? -(smiINT32)lp : *reqid_out;
    }
    return resp;
}

static SNMPAPI_STATUS CALLBACK cb(HSNMP_SESSION s, HWND h, UINT m, WPARAM wp, LPARAM lp, LPVOID data)
{
    HSNMP_ENTITY a, b; HSNMP_CONTEXT c; HSNMP_PDU p;
    (void)h; (void)m; (void)lp; (void)data;
    if (wp == 0 && pSnmpRecvMsg(s, &a, &b, &c, &p) == SNMPAPI_SUCCESS) {
        InterlockedIncrement(&g_cb_count);
        pSnmpFreePdu(p); pSnmpFreeEntity(a); pSnmpFreeEntity(b); pSnmpFreeContext(c);
    }
    return SNMPAPI_SUCCESS;
}

int main(int argc, char **argv)
{
    const char *ip = argc > 1 ? argv[1] : "127.0.0.1";
    const char *rcomm = argc > 2 ? argv[2] : "public";
    const char *wcomm = argc > 3 ? argv[3] : "private";
    int trapsec = argc > 4 ? atoi(argv[4]) : 0;
    smiUINT32 maj, min, lev, tr, rt, r1, r2;
    HMODULE m = LoadLibraryA("wsnmp32.dll");
    HSNMP_ENTITY ent; HSNMP_CONTEXT ctx, wctx;
    smiOCTETS cs;
    HSNMP_PDU r;
    smiVENDORINFO vi;
    char buf[64];
    smiINT type, es, ei;
    HSNMP_VBL vbl;

    if (!m) { printf("nao carregou wsnmp32.dll\n"); return 2; }
    load(m);
    pSnmpGetVendorInfo(&vi);
    printf("wsnmp32: %s %s\n", vi.vendorName, vi.vendorVersionId);
    CHECK(strstr(vi.vendorName, "vidiem-linux") != NULL, "DLL carregada e a versao livre (nao o stub do Wine)");

    CHECK(pSnmpStartup(&maj, &min, &lev, &tr, &rt) == SNMPAPI_SUCCESS && maj == 2, "SnmpStartup");
    pSnmpSetTranslateMode(SNMPAPI_UNTRANSLATED_V1);
    pSnmpSetRetransmitMode(SNMPAPI_ON);

    g_wnd = CreateWindowA("STATIC", "snmptest", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, NULL, NULL);
    g_sess = pSnmpCreateSession(g_wnd, WM_SNMP, NULL, NULL);
    CHECK(g_sess != NULL, "SnmpCreateSession (janela)");

    ent = pSnmpStrToEntity(g_sess, ip);
    CHECK(ent != NULL, "SnmpStrToEntity");
    pSnmpEntityToStr(ent, sizeof(buf), buf);
    CHECK(!strcmp(buf, ip) || strchr(ip, ':'), "SnmpEntityToStr devolve o IP");
    CHECK(pSnmpSetTimeout(ent, 100) == SNMPAPI_SUCCESS, "SnmpSetTimeout (ordinal 105)");
    CHECK(pSnmpSetRetry(ent, 1) == SNMPAPI_SUCCESS, "SnmpSetRetry (ordinal 107)");
    pSnmpGetRetry(ent, &r1, &r2);
    CHECK(r1 == 1, "SnmpGetRetry (ordinal 106) le o valor gravado");

    cs.ptr = (smiLPBYTE)rcomm; cs.len = (smiUINT32)strlen(rcomm);
    ctx = pSnmpStrToContext(g_sess, &cs);
    { smiOCTETS o; pSnmpContextToStr(ctx, &o); CHECK(o.len == cs.len && !memcmp(o.ptr, rcomm, o.len), "SnmpContextToStr"); pSnmpFreeDescriptor(SNMP_SYNTAX_OCTETS, &o); }
    cs.ptr = (smiLPBYTE)wcomm; cs.len = (smiUINT32)strlen(wcomm);
    wctx = pSnmpStrToContext(g_sess, &cs);

    { smiOID a, b; smiINT res;
      pSnmpStrToOid("1.3.6.1.2.1", &a); pSnmpStrToOid(".1.3.6.1.2.1.1", &b);
      pSnmpOidCompare(&a, &b, 0, &res); CHECK(res < 0, "SnmpOidCompare (prefixo e menor)");
      pSnmpOidCompare(&a, &b, 6, &res); CHECK(res == 0, "SnmpOidCompare com maxlen");
      pSnmpFreeDescriptor(SNMP_SYNTAX_OID, (smiLPOPAQUE)&a); pSnmpFreeDescriptor(SNMP_SYNTAX_OID, (smiLPOPAQUE)&b); }

    printf("\n[GET sysDescr.0 / sysName.0 em %s]\n", ip);
    r = request(ent, ctx, SNMP_PDU_GET, "1.3.6.1.2.1.1.1.0", NULL, NULL);
    CHECK(r != NULL, "GET sysDescr.0 respondeu");
    if (r) { pSnmpGetPduData(r, &type, NULL, &es, &ei, &vbl); CHECK(type == SNMP_PDU_RESPONSE && es == 0, "PDU RESPONSE sem erro"); print_vbl(vbl); pSnmpFreeVbl(vbl); pSnmpFreePdu(r); }

    printf("\n[GETNEXT percorrendo system]\n");
    {
        char cur[512] = "1.3.6.1.2.1.1";
        int i, ok = 0;
        for (i = 0; i < 6; i++) {
            r = request(ent, ctx, SNMP_PDU_GETNEXT, cur, NULL, NULL);
            if (!r) break;
            pSnmpGetPduData(r, NULL, NULL, &es, NULL, &vbl);
            if (es) { pSnmpFreeVbl(vbl); pSnmpFreePdu(r); break; }
            print_vbl(vbl);
            { smiOID o; smiVALUE v; pSnmpGetVb(vbl, 1, &o, &v); pSnmpOidToStr(&o, sizeof(cur), cur); pSnmpFreeDescriptor(SNMP_SYNTAX_OID, (smiLPOPAQUE)&o);
              if (v.syntax == SNMP_SYNTAX_OCTETS || v.syntax == SNMP_SYNTAX_OID || v.syntax == SNMP_SYNTAX_IPADDR) pSnmpFreeDescriptor(v.syntax, (smiLPOPAQUE)&v.value.string); }
            pSnmpFreeVbl(vbl); pSnmpFreePdu(r);
            ok++;
        }
        CHECK(ok == 6, "6 passos de GETNEXT");
    }

    printf("\n[SET sysContact.0 com community de escrita]\n");
    {
        smiVALUE v; const char *txt = "teste wsnmp32";
        v.syntax = SNMP_SYNTAX_OCTETS; v.value.string.ptr = (smiLPBYTE)txt; v.value.string.len = (smiUINT32)strlen(txt);
        r = request(ent, wctx, SNMP_PDU_SET, "1.3.6.1.2.1.1.4.0", &v, NULL);
        if (r) { pSnmpGetPduData(r, NULL, NULL, &es, NULL, NULL); printf("      error-status=%d\n", es); CHECK(es == 0, "SET aceito"); pSnmpFreePdu(r); }
        else CHECK(0, "SET respondeu");
        r = request(ent, ctx, SNMP_PDU_GET, "1.3.6.1.2.1.1.4.0", NULL, NULL);
        if (r) { pSnmpGetPduData(r, NULL, NULL, NULL, NULL, &vbl); print_vbl(vbl);
                 { smiOID o; smiVALUE vv; pSnmpGetVb(vbl, 1, &o, &vv); CHECK(vv.syntax == SNMP_SYNTAX_OCTETS && vv.value.string.len == strlen(txt), "valor lido = valor gravado"); }
                 pSnmpFreeVbl(vbl); pSnmpFreePdu(r); }
    }

    printf("\n[GET com community errada -> deve dar TIMEOUT (v1 ignora)]\n");
    {
        smiOCTETS bad; HSNMP_CONTEXT bctx; smiINT32 rid = 0; DWORD t0 = GetTickCount();
        bad.ptr = (smiLPBYTE)"errada"; bad.len = 6;
        bctx = pSnmpStrToContext(g_sess, &bad);
        r = request(ent, bctx, SNMP_PDU_GET, "1.3.6.1.2.1.1.5.0", NULL, &rid);
        printf("      tempo ate o timeout: %lu ms (esperado ~2000 = 1 s x 2 tentativas)\n", (unsigned long)(GetTickCount() - t0));
        CHECK(r == NULL && rid < 0, "notificacao SNMPAPI_TL_TIMEOUT com o request-id em lParam");
        pSnmpFreeContext(bctx);
    }

    printf("\n[sessao com callback]\n");
    {
        HSNMP_SESSION s2 = pSnmpCreateSession(NULL, 0, cb, NULL);
        HSNMP_ENTITY e2 = pSnmpStrToEntity(s2, ip);
        HSNMP_CONTEXT c2 = pSnmpStrToContext(s2, &cs);
        smiOID o; HSNMP_VBL v2; HSNMP_PDU p2; int k;
        cs.ptr = (smiLPBYTE)rcomm; cs.len = (smiUINT32)strlen(rcomm);
        c2 = pSnmpStrToContext(s2, &cs);
        pSnmpStrToOid("1.3.6.1.2.1.1.3.0", &o);
        v2 = pSnmpCreateVbl(s2, &o, NULL);
        for (k = 0; k < 5; k++) { p2 = pSnmpCreatePdu(s2, SNMP_PDU_GET, 0, 0, 0, v2); pSnmpSendMsg(s2, NULL, e2, c2, p2); pSnmpFreePdu(p2); }
        for (k = 0; k < 100 && g_cb_count < 5; k++) Sleep(50);
        CHECK(g_cb_count == 5, "5 respostas entregues pelo callback");
        pSnmpClose(s2);
    }

    if (trapsec > 0) {
        HSNMP_ENTITY s, d; HSNMP_CONTEXT c; HSNMP_PDU p; int got = 0; DWORD end = GetTickCount() + trapsec * 1000;
        printf("\n[traps: SnmpRegister e espera %d s]\n", trapsec);
        CHECK(pSnmpRegister(g_sess, NULL, NULL, NULL, NULL, SNMPAPI_ON) == SNMPAPI_SUCCESS, "SnmpRegister ON");
        printf("PRONTO_PARA_TRAPS\n"); fflush(stdout);
        while ((LONG)(GetTickCount() - end) < 0) {
            if (wait_notif(500, NULL) == 0) {
                while (pSnmpRecvMsg(g_sess, &s, &d, &c, &p) == SNMPAPI_SUCCESS) {
                    char src[64]; smiOCTETS co;
                    pSnmpEntityToStr(s, sizeof(src), src);
                    pSnmpContextToStr(c, &co);
                    pSnmpGetPduData(p, &type, NULL, NULL, NULL, &vbl);
                    printf("  trap de %s community=%.*s tipo=0x%x varbinds=%d\n", src, (int)co.len, co.ptr, type, (int)pSnmpCountVbl(vbl));
                    print_vbl(vbl);
                    pSnmpFreeDescriptor(SNMP_SYNTAX_OCTETS, &co);
                    pSnmpFreeVbl(vbl); pSnmpFreePdu(p); pSnmpFreeEntity(s); pSnmpFreeEntity(d); pSnmpFreeContext(c);
                    got++;
                }
            }
        }
        CHECK(got >= 2, "traps v1 e v2c recebidas");
    }

    pSnmpClose(g_sess);
    pSnmpCleanup();
    printf("\nRESULTADO: %s (%d falha(s))\n", g_fail ? "FALHOU" : "TUDO OK", g_fail);
    return g_fail ? 1 : 0;
}
