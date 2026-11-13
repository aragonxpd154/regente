/*
 * wsnmp32.dll livre para Wine
 * Implementacao da API WinSNMP (v2.0, Microsoft) sobre UDP/Winsock, para
 * rodar o Harris Vidiem Element Management System no Linux (Zorin OS).
 *
 * O wsnmp32 que vem no Wine e so um "stub" (funcoes vazias). Esta DLL
 * substitui ele por uma implementacao real de SNMPv1/SNMPv2c:
 *   - entidades (IP:porta, versao, timeout, retries) e contextos (community)
 *   - PDUs e varbind lists com BER completo (INT, OCTETS, OID, IPADDR,
 *     COUNTER32/64, GAUGE32, TIMETICKS, OPAQUE, NULL e excecoes v2)
 *   - envio assincrono com retransmissao e notificacao de timeout
 *   - notificacao por mensagem de janela (PostMessage) ou callback
 *   - recepcao de traps v1/v2c/inform (SnmpRegister), com traducao
 *     v1 -> v2 (RFC 1908/2576) igual ao WinSNMP do Windows
 *
 * Variaveis de ambiente:
 *   VIDIEM_SNMP_LOG=/caminho/arquivo.log   log de todas as PDUs
 *   VIDIEM_TRAP_PORT=162                   porta UDP de traps (padrao: 162,
 *                                          com recuo automatico para 10162)
 *   VIDIEM_AGENT_PORT=161                  porta dos agentes (padrao 161; util
 *                                          para simuladores de equipamento)
 *
 * Licenca: MIT. Escrito a partir da documentacao publica da Microsoft
 * (winsnmp.h / WinSNMP API) e das RFCs 1157, 1905, 1908 e 3416.
 */
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <winsnmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#define WSNMP_VERSION "1.0.0"

/* ------------------------------------------------------------------ */
/* utilitarios                                                         */
/* ------------------------------------------------------------------ */

static CRITICAL_SECTION g_lock;
static FILE *g_log;
static SNMPAPI_STATUS g_lasterr;
static LONG g_startups;
static smiUINT32 g_translate = SNMPAPI_UNTRANSLATED_V1;
static smiUINT32 g_retransmit = SNMPAPI_ON;
static LONG g_next_reqid = 1000;

static void logmsg(const char *fmt, ...)
{
    va_list ap;
    SYSTEMTIME st;
    if (!g_log) return;
    GetLocalTime(&st);
    fprintf(g_log, "%04d-%02d-%02d %02d:%02d:%02d.%03d ", st.wYear, st.wMonth, st.wDay,
            st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);
    va_start(ap, fmt);
    vfprintf(g_log, fmt, ap);
    va_end(ap);
    fputc('\n', g_log);
    fflush(g_log);
}

static void *xcalloc(size_t n, size_t s) { void *p = calloc(n ? n : 1, s ? s : 1); return p; }

static SNMPAPI_STATUS fail(SNMPAPI_STATUS err) { g_lasterr = err; return SNMPAPI_FAILURE; }

/* ------------------------------------------------------------------ */
/* tabela de handles                                                   */
/* ------------------------------------------------------------------ */

enum { H_FREE = 0, H_SESSION = 1, H_ENTITY = 2, H_CONTEXT = 3, H_PDU = 4, H_VBL = 5 };

typedef struct { int type; unsigned gen; HANDLE owner; void *obj; } slot_t;

static slot_t *g_slots;
static unsigned g_nslots;
static unsigned g_free_hint = 1;

#define IDX_BITS 20
#define IDX_MASK ((1u << IDX_BITS) - 1)

static HANDLE h_make(unsigned idx, int type, unsigned gen)
{
    return (HANDLE)(ULONG_PTR)(idx | ((unsigned)type << 24) | ((gen & 0xf) << 28));
}

static HANDLE h_alloc(int type, void *obj, HANDLE owner)
{
    unsigned i;
    for (i = g_free_hint; i < g_nslots; i++)
        if (g_slots[i].type == H_FREE) goto found;
    for (i = 1; i < g_free_hint && i < g_nslots; i++)
        if (g_slots[i].type == H_FREE) goto found;
    {
        unsigned n = g_nslots ? g_nslots * 2 : 1024;
        slot_t *ns;
        if (n > IDX_MASK) n = IDX_MASK;
        if (n <= g_nslots) return NULL;
        ns = realloc(g_slots, n * sizeof(slot_t));
        if (!ns) return NULL;
        memset(ns + g_nslots, 0, (n - g_nslots) * sizeof(slot_t));
        i = g_nslots ? g_nslots : 1;
        g_slots = ns;
        g_nslots = n;
    }
found:
    g_slots[i].type = type;
    g_slots[i].gen++;
    g_slots[i].obj = obj;
    g_slots[i].owner = owner;
    g_free_hint = i + 1;
    return h_make(i, type, g_slots[i].gen);
}

static void *h_get(HANDLE h, int type)
{
    ULONG_PTR v = (ULONG_PTR)h;
    unsigned idx = v & IDX_MASK;
    if (!v || ((v >> 24) & 0xf) != (unsigned)type) return NULL;
    if (idx == 0 || idx >= g_nslots) return NULL;
    if (g_slots[idx].type != type || (g_slots[idx].gen & 0xf) != ((v >> 28) & 0xf)) return NULL;
    return g_slots[idx].obj;
}

/* ------------------------------------------------------------------ */
/* objetos                                                             */
/* ------------------------------------------------------------------ */

typedef struct { smiOID name; smiVALUE value; } vb_t;
typedef struct { int count, cap; vb_t *items; } vbl_t;

typedef struct {
    int type;
    smiINT32 reqid;
    smiINT errstat;   /* non_repeaters em GETBULK */
    smiINT errindex;  /* max_repetitions em GETBULK */
    vbl_t vbl;
} pdu_t;

typedef struct {
    struct sockaddr_in addr;
    int version;          /* 0 = v1, 1 = v2c */
    smiTIMETICKS timeout; /* centesimos de segundo */
    smiUINT32 retry;
} entity_t;

typedef struct { smiUINT32 len; BYTE *data; } context_t;

typedef struct qmsg {
    struct qmsg *next;
    struct sockaddr_in from;
    struct sockaddr_in to;
    int version;
    context_t community;
    pdu_t *pdu;
} qmsg_t;

typedef struct {
    HWND hwnd;
    UINT msg;
    SNMPAPI_CALLBACK cb;
    LPVOID cbdata;
    qmsg_t *qhead, *qtail;
    SNMPAPI_STATUS lasterr;
} session_t;

typedef struct pending {
    struct pending *next;
    HSNMP_SESSION session;
    smiINT32 reqid;
    struct sockaddr_in to;
    BYTE *pkt;
    int pktlen;
    int tries_left;
    DWORD interval_ms;
    DWORD deadline;
} pending_t;

typedef struct reg {
    struct reg *next;
    HSNMP_SESSION session;
    int has_src;
    struct sockaddr_in src;
    smiOID oid;          /* len 0 = todas as notificacoes */
    context_t community; /* len 0 = qualquer community */
} reg_t;

static pending_t *g_pending;
static reg_t *g_regs;
static SOCKET g_sock = INVALID_SOCKET;      /* requisicoes (porta efemera) */
static SOCKET g_trapsock = INVALID_SOCKET;  /* traps (162) */
static unsigned short g_trapport;
static HANDLE g_thread;
static volatile LONG g_stop;

/* ---- copia/liberacao de valores --------------------------------- */

static int is_octets_syntax(smiUINT32 s)
{
    return s == SNMP_SYNTAX_OCTETS || s == SNMP_SYNTAX_IPADDR || s == SNMP_SYNTAX_OPAQUE ||
           s == SNMP_SYNTAX_NSAPADDR || s == SNMP_SYNTAX_BITS;
}

static void value_free(smiVALUE *v)
{
    if (is_octets_syntax(v->syntax)) { free(v->value.string.ptr); v->value.string.ptr = NULL; v->value.string.len = 0; }
    else if (v->syntax == SNMP_SYNTAX_OID) { free(v->value.oid.ptr); v->value.oid.ptr = NULL; v->value.oid.len = 0; }
}

static int oid_copy(const smiOID *src, smiOID *dst)
{
    dst->len = 0; dst->ptr = NULL;
    if (!src || !src->len || !src->ptr) return 1;
    dst->ptr = malloc(src->len * sizeof(smiUINT32));
    if (!dst->ptr) return 0;
    memcpy(dst->ptr, src->ptr, src->len * sizeof(smiUINT32));
    dst->len = src->len;
    return 1;
}

static int octets_copy(const smiOCTETS *src, smiOCTETS *dst)
{
    dst->len = 0; dst->ptr = NULL;
    if (!src || !src->len) { dst->ptr = xcalloc(1, 1); return dst->ptr != NULL; }
    if (!src->ptr) return 0;
    dst->ptr = malloc(src->len + 1);
    if (!dst->ptr) return 0;
    memcpy(dst->ptr, src->ptr, src->len);
    dst->ptr[src->len] = 0;
    dst->len = src->len;
    return 1;
}

static int value_copy(const smiVALUE *src, smiVALUE *dst)
{
    memset(dst, 0, sizeof(*dst));
    if (!src) { dst->syntax = SNMP_SYNTAX_NULL; return 1; }
    dst->syntax = src->syntax;
    if (is_octets_syntax(src->syntax)) return octets_copy(&src->value.string, &dst->value.string);
    if (src->syntax == SNMP_SYNTAX_OID) return oid_copy(&src->value.oid, &dst->value.oid);
    dst->value = src->value;
    return 1;
}

static void vbl_clear(vbl_t *l)
{
    int i;
    for (i = 0; i < l->count; i++) { free(l->items[i].name.ptr); value_free(&l->items[i].value); }
    free(l->items);
    l->items = NULL; l->count = l->cap = 0;
}

static int vbl_append(vbl_t *l, const smiOID *name, const smiVALUE *value)
{
    vb_t *vb;
    if (l->count == l->cap) {
        int nc = l->cap ? l->cap * 2 : 8;
        vb_t *ni = realloc(l->items, nc * sizeof(vb_t));
        if (!ni) return 0;
        l->items = ni; l->cap = nc;
    }
    vb = &l->items[l->count];
    if (!oid_copy(name, &vb->name)) return 0;
    if (!value_copy(value, &vb->value)) { free(vb->name.ptr); return 0; }
    l->count++;
    return 1;
}

static int vbl_copy(const vbl_t *src, vbl_t *dst)
{
    int i;
    memset(dst, 0, sizeof(*dst));
    for (i = 0; i < src->count; i++)
        if (!vbl_append(dst, &src->items[i].name, &src->items[i].value)) { vbl_clear(dst); return 0; }
    return 1;
}

static void pdu_free(pdu_t *p) { if (p) { vbl_clear(&p->vbl); free(p); } }

static pdu_t *pdu_dup(const pdu_t *p)
{
    pdu_t *n = xcalloc(1, sizeof(*n));
    if (!n) return NULL;
    n->type = p->type; n->reqid = p->reqid; n->errstat = p->errstat; n->errindex = p->errindex;
    if (!vbl_copy(&p->vbl, &n->vbl)) { free(n); return NULL; }
    return n;
}

static void ctx_set(context_t *c, const BYTE *d, smiUINT32 len)
{
    c->data = malloc(len + 1);
    if (!c->data) { c->len = 0; return; }
    if (len) memcpy(c->data, d, len);
    c->data[len] = 0;
    c->len = len;
}

static void qmsg_free(qmsg_t *m)
{
    if (!m) return;
    free(m->community.data);
    pdu_free(m->pdu);
    free(m);
}

/* ------------------------------------------------------------------ */
/* BER                                                                 */
/* ------------------------------------------------------------------ */

typedef struct { BYTE *d; int len, cap; int err; } buf_t;

static void b_put(buf_t *b, const void *p, int n)
{
    if (b->err || n <= 0) return;
    if (b->len + n > b->cap) {
        int nc = b->cap ? b->cap : 256;
        BYTE *nd;
        while (nc < b->len + n) nc *= 2;
        nd = realloc(b->d, nc);
        if (!nd) { b->err = 1; return; }
        b->d = nd; b->cap = nc;
    }
    memcpy(b->d + b->len, p, n);
    b->len += n;
}

static void b_byte(buf_t *b, BYTE c) { b_put(b, &c, 1); }

static void b_len(buf_t *b, int n)
{
    if (n < 0x80) b_byte(b, (BYTE)n);
    else if (n < 0x100) { b_byte(b, 0x81); b_byte(b, (BYTE)n); }
    else if (n < 0x10000) { b_byte(b, 0x82); b_byte(b, (BYTE)(n >> 8)); b_byte(b, (BYTE)n); }
    else { b_byte(b, 0x83); b_byte(b, (BYTE)(n >> 16)); b_byte(b, (BYTE)(n >> 8)); b_byte(b, (BYTE)n); }
}

static void b_tlv(buf_t *b, BYTE tag, const BYTE *v, int n) { b_byte(b, tag); b_len(b, n); b_put(b, v, n); }

static void b_wrap(buf_t *b, BYTE tag, buf_t *inner)
{
    if (inner->err) b->err = 1;
    b_tlv(b, tag, inner->d, inner->len);
    free(inner->d);
    memset(inner, 0, sizeof(*inner));
}

static void b_int(buf_t *b, BYTE tag, LONG v)
{
    BYTE t[5]; int n = 0, i; BYTE out[5];
    unsigned long u = (unsigned long)v;
    for (i = 3; i >= 0; i--) t[n++] = (BYTE)(u >> (8 * i));
    i = 0;
    while (i < 3 && ((t[i] == 0x00 && !(t[i + 1] & 0x80)) || (t[i] == 0xff && (t[i + 1] & 0x80)))) i++;
    memcpy(out, t + i, 4 - i);
    b_tlv(b, tag, out, 4 - i);
}

static void b_uint64(buf_t *b, BYTE tag, ULONGLONG v)
{
    BYTE t[9]; int n = 0, i;
    t[n++] = 0;
    for (i = 7; i >= 0; i--) t[n++] = (BYTE)(v >> (8 * i));
    i = 0;
    while (i < 8 && t[i] == 0 && !(t[i + 1] & 0x80)) i++;
    b_tlv(b, tag, t + i, 9 - i);
}

static void b_subid(buf_t *c, smiUINT32 v)
{
    BYTE tmp[5]; int n = 0, k;
    tmp[n++] = (BYTE)(v & 0x7f);
    v >>= 7;
    while (v) { tmp[n++] = (BYTE)(0x80 | (v & 0x7f)); v >>= 7; }
    for (k = n - 1; k >= 0; k--) b_byte(c, tmp[k]);
}

static void b_oid(buf_t *b, const smiOID *o)
{
    buf_t c = {0};
    smiUINT32 i;
    if (!o || o->len == 0 || !o->ptr) { BYTE z = 0; b_tlv(b, 0x06, &z, 1); return; } /* 0.0 */
    if (o->len == 1) b_subid(&c, o->ptr[0] * 40);
    else b_subid(&c, o->ptr[0] * 40 + o->ptr[1]);
    for (i = 2; i < o->len; i++) b_subid(&c, o->ptr[i]);
    b_wrap(b, 0x06, &c);
}

static void b_value(buf_t *b, const smiVALUE *v)
{
    switch (v->syntax) {
    case SNMP_SYNTAX_INT: b_int(b, 0x02, v->value.sNumber); break;
    case SNMP_SYNTAX_OCTETS: case SNMP_SYNTAX_IPADDR: case SNMP_SYNTAX_OPAQUE:
    case SNMP_SYNTAX_NSAPADDR: case SNMP_SYNTAX_BITS:
        b_tlv(b, (BYTE)(v->syntax == SNMP_SYNTAX_BITS ? 0x04 : v->syntax), v->value.string.ptr, v->value.string.len);
        break;
    case SNMP_SYNTAX_OID: b_oid(b, &v->value.oid); break;
    case SNMP_SYNTAX_CNTR32: case SNMP_SYNTAX_GAUGE32: case SNMP_SYNTAX_TIMETICKS: case SNMP_SYNTAX_UINT32:
        b_uint64(b, (BYTE)v->syntax, v->value.uNumber); break;
    case SNMP_SYNTAX_CNTR64:
        b_uint64(b, 0x46, ((ULONGLONG)v->value.hNumber.hipart << 32) | v->value.hNumber.lopart); break;
    case SNMP_SYNTAX_NOSUCHOBJECT: case SNMP_SYNTAX_NOSUCHINSTANCE: case SNMP_SYNTAX_ENDOFMIBVIEW:
        b_tlv(b, (BYTE)v->syntax, NULL, 0); break;
    default: b_tlv(b, 0x05, NULL, 0); break;
    }
}

static void b_vbl(buf_t *b, const vbl_t *l)
{
    buf_t all = {0};
    int i;
    for (i = 0; i < l->count; i++) {
        buf_t one = {0};
        b_oid(&one, &l->items[i].name);
        b_value(&one, &l->items[i].value);
        b_wrap(&all, 0x30, &one);
    }
    b_wrap(b, 0x30, &all);
}

/* Monta a mensagem SNMP completa (v1 ou v2c). */
static int encode_msg(int version, const context_t *comm, const pdu_t *p, buf_t *out)
{
    buf_t msg = {0}, pdu = {0};
    b_int(&msg, 0x02, version);
    b_tlv(&msg, 0x04, comm->data, comm->len);
    if (p->type == SNMP_PDU_V1TRAP) return 0; /* nao usado pelo EM */
    b_int(&pdu, 0x02, p->reqid);
    b_int(&pdu, 0x02, p->errstat);
    b_int(&pdu, 0x02, p->errindex);
    b_vbl(&pdu, &p->vbl);
    b_wrap(&msg, (BYTE)p->type, &pdu);
    b_wrap(out, 0x30, &msg);
    return !out->err;
}

/* ---- decodificador ---------------------------------------------- */

typedef struct { const BYTE *p; int len; } rd_t;

static int r_tlv(rd_t *r, BYTE *tag, rd_t *val)
{
    int n, l;
    if (r->len < 2) return 0;
    *tag = r->p[0];
    l = r->p[1];
    n = 2;
    if (l & 0x80) {
        int k = l & 0x7f, i;
        if (k == 0 || k > 3 || r->len < 2 + k) return 0;
        l = 0;
        for (i = 0; i < k; i++) l = (l << 8) | r->p[2 + i];
        n += k;
    }
    if (l < 0 || n + l > r->len) return 0;
    val->p = r->p + n;
    val->len = l;
    r->p += n + l;
    r->len -= n + l;
    return 1;
}

static LONGLONG r_sint(const rd_t *v)
{
    LONGLONG x = 0; int i;
    if (v->len == 0) return 0;
    x = (v->p[0] & 0x80) ? -1 : 0;
    for (i = 0; i < v->len && i < 9; i++) x = (x << 8) | v->p[i];
    return x;
}

static ULONGLONG r_uint(const rd_t *v)
{
    ULONGLONG x = 0; int i;
    for (i = 0; i < v->len && i < 9; i++) x = (x << 8) | v->p[i];
    return x;
}

static int r_oid(const rd_t *v, smiOID *o)
{
    smiUINT32 tmp[MAXOBJIDSIZE + 1];
    int n = 0, i;
    smiUINT32 acc = 0;
    o->len = 0; o->ptr = NULL;
    for (i = 0; i < v->len; i++) {
        acc = (acc << 7) | (v->p[i] & 0x7f);
        if (!(v->p[i] & 0x80)) {
            if (n == 0) {
                if (acc < 40) { tmp[n++] = 0; tmp[n++] = acc; }
                else if (acc < 80) { tmp[n++] = 1; tmp[n++] = acc - 40; }
                else { tmp[n++] = 2; tmp[n++] = acc - 80; }
            } else {
                if (n >= MAXOBJIDSIZE) return 0;
                tmp[n++] = acc;
            }
            acc = 0;
        }
    }
    if (n == 0) return 1;
    o->ptr = malloc(n * sizeof(smiUINT32));
    if (!o->ptr) return 0;
    memcpy(o->ptr, tmp, n * sizeof(smiUINT32));
    o->len = n;
    return 1;
}

static int r_value(BYTE tag, const rd_t *v, smiVALUE *out)
{
    memset(out, 0, sizeof(*out));
    switch (tag) {
    case 0x02: out->syntax = SNMP_SYNTAX_INT; out->value.sNumber = (smiINT)r_sint(v); return 1;
    case 0x04: case 0x40: case 0x44: case 0x45: {
        smiOCTETS s; s.len = v->len; s.ptr = (smiLPBYTE)v->p;
        out->syntax = tag;
        return octets_copy(&s, &out->value.string);
    }
    case 0x05: out->syntax = SNMP_SYNTAX_NULL; return 1;
    case 0x06: out->syntax = SNMP_SYNTAX_OID; return r_oid(v, &out->value.oid);
    case 0x41: case 0x42: case 0x43: case 0x47:
        out->syntax = tag; out->value.uNumber = (smiUINT32)r_uint(v); return 1;
    case 0x46: {
        ULONGLONG x = r_uint(v);
        out->syntax = SNMP_SYNTAX_CNTR64;
        out->value.hNumber.hipart = (smiUINT32)(x >> 32);
        out->value.hNumber.lopart = (smiUINT32)x;
        return 1;
    }
    case 0x80: case 0x81: case 0x82: out->syntax = tag; return 1;
    default: out->syntax = SNMP_SYNTAX_NULL; return 1;
    }
}

static int r_vbl(rd_t *r, vbl_t *l)
{
    BYTE tag; rd_t seq;
    if (!r_tlv(r, &tag, &seq) || tag != 0x30) return 0;
    while (seq.len > 0) {
        rd_t one, nm, vv;
        BYTE t1, t2, t3;
        smiOID oid; smiVALUE val;
        if (!r_tlv(&seq, &t1, &one) || t1 != 0x30) return 0;
        if (!r_tlv(&one, &t2, &nm) || t2 != 0x06) return 0;
        if (!r_tlv(&one, &t3, &vv)) return 0;
        if (!r_oid(&nm, &oid)) return 0;
        if (!r_value(t3, &vv, &val)) { free(oid.ptr); return 0; }
        if (!vbl_append(l, &oid, &val)) { free(oid.ptr); value_free(&val); return 0; }
        free(oid.ptr);
        value_free(&val);
    }
    return 1;
}

static const smiUINT32 OID_SYSUPTIME[] = {1,3,6,1,2,1,1,3,0};
static const smiUINT32 OID_TRAPOID[] = {1,3,6,1,6,3,1,1,4,1,0};
static const smiUINT32 OID_TRAPENT[] = {1,3,6,1,6,3,1,1,4,3,0};
static const smiUINT32 OID_STDTRAPS[] = {1,3,6,1,6,3,1,1,5};

/* Decodifica uma mensagem. Traps v1 sao convertidas para o formato v2. */
static int decode_msg(const BYTE *data, int len, int *version, context_t *comm, pdu_t **out)
{
    rd_t r = { data, len }, msg, v, c, pdu;
    BYTE tag, ptag;
    pdu_t *p;
    *out = NULL;
    memset(comm, 0, sizeof(*comm));
    if (!r_tlv(&r, &tag, &msg) || tag != 0x30) return 0;
    if (!r_tlv(&msg, &tag, &v) || tag != 0x02) return 0;
    *version = (int)r_sint(&v);
    if (*version != 0 && *version != 1) return 0;
    if (!r_tlv(&msg, &tag, &c) || tag != 0x04) return 0;
    if (!r_tlv(&msg, &ptag, &pdu)) return 0;
    p = xcalloc(1, sizeof(*p));
    if (!p) return 0;
    p->type = ptag;
    if (ptag == SNMP_PDU_V1TRAP) {
        rd_t ent, aa, gen, spec, ts;
        BYTE t;
        smiOID enterprise = {0, NULL}, toid;
        smiVALUE val;
        smiUINT32 tmp[MAXOBJIDSIZE + 2];
        LONG g, s;
        if (!r_tlv(&pdu, &t, &ent) || t != 0x06) goto bad;
        if (!r_tlv(&pdu, &t, &aa)) goto bad;
        if (!r_tlv(&pdu, &t, &gen)) goto bad;
        if (!r_tlv(&pdu, &t, &spec)) goto bad;
        if (!r_tlv(&pdu, &t, &ts)) goto bad;
        if (!r_oid(&ent, &enterprise)) goto bad;
        g = (LONG)r_sint(&gen);
        s = (LONG)r_sint(&spec);
        p->type = SNMP_PDU_TRAP;
        p->reqid = 0;
        /* sysUpTime.0 */
        { smiOID o = { 9, (smiLPUINT32)OID_SYSUPTIME };
          val.syntax = SNMP_SYNTAX_TIMETICKS; val.value.uNumber = (smiUINT32)r_uint(&ts);
          vbl_append(&p->vbl, &o, &val); }
        /* snmpTrapOID.0 */
        if (g >= 0 && g < 6) {
            memcpy(tmp, OID_STDTRAPS, sizeof(OID_STDTRAPS));
            tmp[9] = (smiUINT32)g + 1;
            toid.len = 10;
        } else {
            smiUINT32 n = enterprise.len > MAXOBJIDSIZE ? MAXOBJIDSIZE : enterprise.len;
            if (n) memcpy(tmp, enterprise.ptr, n * sizeof(smiUINT32));
            tmp[n] = 0;
            tmp[n + 1] = (smiUINT32)s;
            toid.len = n + 2;
        }
        toid.ptr = tmp;
        { smiOID o = { 11, (smiLPUINT32)OID_TRAPOID };
          val.syntax = SNMP_SYNTAX_OID; val.value.oid = toid;
          vbl_append(&p->vbl, &o, &val); }
        if (!r_vbl(&pdu, &p->vbl)) { free(enterprise.ptr); goto bad; }
        /* snmpTrapEnterprise.0 */
        { smiOID o = { 11, (smiLPUINT32)OID_TRAPENT };
          val.syntax = SNMP_SYNTAX_OID; val.value.oid = enterprise;
          vbl_append(&p->vbl, &o, &val); }
        free(enterprise.ptr);
    } else {
        rd_t a, b2, e;
        BYTE t;
        if (!r_tlv(&pdu, &t, &a) || t != 0x02) goto bad;
        if (!r_tlv(&pdu, &t, &b2) || t != 0x02) goto bad;
        if (!r_tlv(&pdu, &t, &e) || t != 0x02) goto bad;
        p->reqid = (smiINT32)r_sint(&a);
        p->errstat = (smiINT)r_sint(&b2);
        p->errindex = (smiINT)r_sint(&e);
        if (!r_vbl(&pdu, &p->vbl)) goto bad;
    }
    ctx_set(comm, c.p, c.len);
    *out = p;
    return 1;
bad:
    pdu_free(p);
    return 0;
}

/* ------------------------------------------------------------------ */
/* log legivel                                                         */
/* ------------------------------------------------------------------ */

static const char *pdu_name(int t)
{
    switch (t) {
    case SNMP_PDU_GET: return "GET"; case SNMP_PDU_GETNEXT: return "GETNEXT";
    case SNMP_PDU_RESPONSE: return "RESPONSE"; case SNMP_PDU_SET: return "SET";
    case SNMP_PDU_V1TRAP: return "TRAPv1"; case SNMP_PDU_GETBULK: return "GETBULK";
    case SNMP_PDU_INFORM: return "INFORM"; case SNMP_PDU_TRAP: return "TRAP";
    }
    return "?";
}

static void oid_fmt(const smiOID *o, char *s, int n)
{
    smiUINT32 i; int k = 0;
    s[0] = 0;
    for (i = 0; o && i < o->len && k < n - 12; i++)
        k += snprintf(s + k, n - k, i ? ".%lu" : "%lu", (unsigned long)o->ptr[i]);
}

static void log_pdu(const char *dir, const struct sockaddr_in *a, int ver, const pdu_t *p)
{
    int i;
    char o[512];
    if (!g_log) return;
    logmsg("%s %s v%s %s:%u reqid=%ld err=%d idx=%d nvb=%d", dir, pdu_name(p->type), ver ? "2c" : "1",
           inet_ntoa(a->sin_addr), ntohs(a->sin_port), (long)p->reqid, p->errstat, p->errindex, p->vbl.count);
    for (i = 0; i < p->vbl.count && i < 40; i++) {
        const smiVALUE *v = &p->vbl.items[i].value;
        oid_fmt(&p->vbl.items[i].name, o, sizeof(o));
        if (v->syntax == SNMP_SYNTAX_INT) logmsg("    %s = INT %d", o, v->value.sNumber);
        else if (is_octets_syntax(v->syntax)) logmsg("    %s = OCTETS(%lu) \"%.60s\"", o, (unsigned long)v->value.string.len, v->value.string.ptr ? (char *)v->value.string.ptr : "");
        else if (v->syntax == SNMP_SYNTAX_OID) { char o2[512]; oid_fmt(&v->value.oid, o2, sizeof(o2)); logmsg("    %s = OID %s", o, o2); }
        else if (v->syntax == SNMP_SYNTAX_NULL) logmsg("    %s = NULL", o);
        else logmsg("    %s = 0x%02lx %lu", o, (unsigned long)v->syntax, (unsigned long)v->value.uNumber);
    }
}

/* ------------------------------------------------------------------ */
/* notificacao                                                          */
/* ------------------------------------------------------------------ */

typedef struct notif { struct notif *next; HSNMP_SESSION s; HWND hwnd; UINT msg; SNMPAPI_CALLBACK cb; LPVOID data; WPARAM wp; LPARAM lp; } notif_t;

static void notif_add(notif_t **list, HSNMP_SESSION hs, session_t *s, WPARAM wp, LPARAM lp)
{
    notif_t *n = xcalloc(1, sizeof(*n));
    if (!n) return;
    n->s = hs; n->hwnd = s->hwnd; n->msg = s->msg; n->cb = s->cb; n->data = s->cbdata; n->wp = wp; n->lp = lp;
    n->next = *list; *list = n;
}

/* entrega as notificacoes FORA do lock */
static void notif_deliver(notif_t *list)
{
    /* inverte para manter a ordem de chegada */
    notif_t *rev = NULL;
    while (list) { notif_t *n = list->next; list->next = rev; rev = list; list = n; }
    while (rev) {
        notif_t *n = rev->next;
        if (rev->cb) rev->cb(rev->s, rev->hwnd, rev->msg, rev->wp, rev->lp, rev->data);
        else if (rev->hwnd) PostMessageA(rev->hwnd, rev->msg, rev->wp, rev->lp);
        free(rev);
        rev = n;
    }
}

static void session_enqueue(session_t *s, qmsg_t *m)
{
    m->next = NULL;
    if (s->qtail) s->qtail->next = m; else s->qhead = m;
    s->qtail = m;
}

/* ------------------------------------------------------------------ */
/* rede                                                                 */
/* ------------------------------------------------------------------ */

static SOCKET open_udp(unsigned short port)
{
    struct sockaddr_in a;
    SOCKET s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (s == INVALID_SOCKET) return s;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = htonl(INADDR_ANY);
    a.sin_port = htons(port);
    if (port) { BOOL yes = TRUE; setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (const char *)&yes, sizeof(yes)); }
    if (bind(s, (struct sockaddr *)&a, sizeof(a)) == SOCKET_ERROR) { closesocket(s); return INVALID_SOCKET; }
    { int sz = 1 << 20; setsockopt(s, SOL_SOCKET, SO_RCVBUF, (const char *)&sz, sizeof(sz)); }
    return s;
}

static int ensure_trapsock(void)
{
    const char *env;
    if (g_trapsock != INVALID_SOCKET) return 1;
    env = getenv("VIDIEM_TRAP_PORT");
    if (env && atoi(env) > 0) {
        g_trapport = (unsigned short)atoi(env);
        g_trapsock = open_udp(g_trapport);
    } else {
        g_trapport = 162;
        g_trapsock = open_udp(162);
        if (g_trapsock == INVALID_SOCKET) {
            logmsg("AVISO: nao foi possivel abrir UDP/162 (erro %d). Tentando 10162.", WSAGetLastError());
            g_trapport = 10162;
            g_trapsock = open_udp(10162);
        }
    }
    if (g_trapsock == INVALID_SOCKET) { logmsg("ERRO: porta de traps %u indisponivel (erro %d)", g_trapport, WSAGetLastError()); return 0; }
    logmsg("Recebendo traps em UDP/%u", g_trapport);
    return 1;
}

static int addr_eq(const struct sockaddr_in *a, const struct sockaddr_in *b)
{
    return a->sin_addr.s_addr == b->sin_addr.s_addr;
}

static int oid_prefix(const smiOID *prefix, const smiOID *o)
{
    if (prefix->len > o->len) return 0;
    return !prefix->len || !memcmp(prefix->ptr, o->ptr, prefix->len * sizeof(smiUINT32));
}

static void handle_response(const BYTE *buf, int n, const struct sockaddr_in *from, notif_t **nl)
{
    int ver; context_t comm; pdu_t *p;
    pending_t **pp, *hit = NULL, **hitpp = NULL;
    if (!decode_msg(buf, n, &ver, &comm, &p)) { logmsg("RX mensagem invalida de %s (%d bytes)", inet_ntoa(from->sin_addr), n); return; }
    log_pdu("RX", from, ver, p);
    if (p->type != SNMP_PDU_RESPONSE) { free(comm.data); pdu_free(p); return; }
    for (pp = &g_pending; *pp; pp = &(*pp)->next) {
        if ((*pp)->reqid == p->reqid) {
            if (addr_eq(&(*pp)->to, from)) { hit = *pp; hitpp = pp; break; }
            if (!hit) { hit = *pp; hitpp = pp; }
        }
    }
    if (!hit) { logmsg("   (resposta sem requisicao pendente; descartada)"); free(comm.data); pdu_free(p); return; }
    *hitpp = hit->next;
    {
        session_t *s = h_get(hit->session, H_SESSION);
        if (s) {
            qmsg_t *m = xcalloc(1, sizeof(*m));
            if (m) {
                m->from = *from;
                m->to.sin_family = AF_INET;
                m->version = ver;
                m->community = comm; comm.data = NULL;
                m->pdu = p; p = NULL;
                session_enqueue(s, m);
                notif_add(nl, hit->session, s, 0, (LPARAM)m->pdu->reqid);
            }
        }
    }
    free(hit->pkt);
    free(hit);
    free(comm.data);
    pdu_free(p);
}

static void handle_trap(const BYTE *buf, int n, const struct sockaddr_in *from, notif_t **nl)
{
    int ver; context_t comm; pdu_t *p;
    reg_t *r;
    smiOID trapoid = {0, NULL};
    if (!decode_msg(buf, n, &ver, &comm, &p)) { logmsg("RX trap invalida de %s", inet_ntoa(from->sin_addr)); return; }
    log_pdu("RX", from, ver, p);
    if (p->type == SNMP_PDU_INFORM) {
        /* confirma o INFORM */
        buf_t out = {0};
        pdu_t ack = *p;
        ack.type = SNMP_PDU_RESPONSE; ack.errstat = 0; ack.errindex = 0;
        if (encode_msg(ver, &comm, &ack, &out))
            sendto(g_trapsock, (const char *)out.d, out.len, 0, (const struct sockaddr *)from, sizeof(*from));
        free(out.d);
    }
    if (p->type != SNMP_PDU_TRAP && p->type != SNMP_PDU_INFORM) { free(comm.data); pdu_free(p); return; }
    if (p->vbl.count >= 2 && p->vbl.items[1].value.syntax == SNMP_SYNTAX_OID) trapoid = p->vbl.items[1].value.value.oid;
    for (r = g_regs; r; r = r->next) {
        session_t *s = h_get(r->session, H_SESSION);
        qmsg_t *m;
        if (!s) continue;
        if (r->has_src && !addr_eq(&r->src, from)) continue;
        if (r->oid.len && !oid_prefix(&r->oid, &trapoid)) continue;
        if (r->community.len && (r->community.len != comm.len || memcmp(r->community.data, comm.data, comm.len))) continue;
        /* uma copia por sessao registrada (sem duplicar se a sessao tem varios registros) */
        {
            reg_t *q; int dup = 0;
            for (q = g_regs; q != r; q = q->next) if (q->session == r->session &&
                (!q->has_src || addr_eq(&q->src, from)) && (!q->oid.len || oid_prefix(&q->oid, &trapoid))) { dup = 1; break; }
            if (dup) continue;
        }
        m = xcalloc(1, sizeof(*m));
        if (!m) continue;
        m->from = *from;
        m->to.sin_family = AF_INET;
        m->to.sin_port = htons(g_trapport);
        m->version = ver;
        ctx_set(&m->community, comm.data, comm.len);
        m->pdu = pdu_dup(p);
        if (!m->pdu) { qmsg_free(m); continue; }
        session_enqueue(s, m);
        notif_add(nl, r->session, s, 0, 0);
    }
    free(comm.data);
    pdu_free(p);
}

static DWORD WINAPI worker(LPVOID unused)
{
    static BYTE buf[65536];
    (void)unused;
    while (!g_stop) {
        fd_set fds;
        struct timeval tv = { 0, 50000 };
        int maxfd = 0, rc;
        notif_t *nl = NULL;
        DWORD now;
        pending_t **pp;

        FD_ZERO(&fds);
        EnterCriticalSection(&g_lock);
        if (g_sock != INVALID_SOCKET) FD_SET(g_sock, &fds);
        if (g_trapsock != INVALID_SOCKET) FD_SET(g_trapsock, &fds);
        LeaveCriticalSection(&g_lock);
        rc = select(maxfd, &fds, NULL, NULL, &tv);
        if (rc < 0) Sleep(20);

        EnterCriticalSection(&g_lock);
        if (rc > 0) {
            struct sockaddr_in from; int fl = sizeof(from), n;
            if (g_sock != INVALID_SOCKET && FD_ISSET(g_sock, &fds)) {
                n = recvfrom(g_sock, (char *)buf, sizeof(buf), 0, (struct sockaddr *)&from, &fl);
                if (n > 0) handle_response(buf, n, &from, &nl);
            }
            fl = sizeof(from);
            if (g_trapsock != INVALID_SOCKET && FD_ISSET(g_trapsock, &fds)) {
                n = recvfrom(g_trapsock, (char *)buf, sizeof(buf), 0, (struct sockaddr *)&from, &fl);
                if (n > 0) handle_trap(buf, n, &from, &nl);
            }
        }
        /* retransmissoes e timeouts */
        now = GetTickCount();
        pp = &g_pending;
        while (*pp) {
            pending_t *q = *pp;
            if ((LONG)(now - q->deadline) >= 0) {
                if (q->tries_left > 0) {
                    q->tries_left--;
                    q->deadline = now + q->interval_ms;
                    sendto(g_sock, (const char *)q->pkt, q->pktlen, 0, (struct sockaddr *)&q->to, sizeof(q->to));
                    logmsg("TX retransmissao reqid=%ld para %s (restam %d)", (long)q->reqid, inet_ntoa(q->to.sin_addr), q->tries_left);
                } else {
                    session_t *s = h_get(q->session, H_SESSION);
                    logmsg("TIMEOUT reqid=%ld %s", (long)q->reqid, inet_ntoa(q->to.sin_addr));
                    if (s) { s->lasterr = SNMPAPI_TL_TIMEOUT; notif_add(&nl, q->session, s, SNMPAPI_TL_TIMEOUT, (LPARAM)q->reqid); }
                    *pp = q->next;
                    free(q->pkt);
                    free(q);
                    continue;
                }
            }
            pp = &q->next;
        }
        LeaveCriticalSection(&g_lock);
        notif_deliver(nl);
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* API: configuracao                                                    */
/* ------------------------------------------------------------------ */

SNMPAPI_STATUS WINAPI SnmpGetTranslateMode(smiLPUINT32 mode)
{
    if (!mode) return fail(SNMPAPI_NOOP);
    *mode = g_translate;
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetTranslateMode(smiUINT32 mode)
{
    if (mode > SNMPAPI_UNTRANSLATED_V2) return fail(SNMPAPI_MODE_INVALID);
    g_translate = mode;
    logmsg("SnmpSetTranslateMode(%lu)", (unsigned long)mode);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpGetRetransmitMode(smiLPUINT32 mode)
{
    if (!mode) return fail(SNMPAPI_NOOP);
    *mode = g_retransmit;
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetRetransmitMode(smiUINT32 mode)
{
    if (mode > SNMPAPI_ON) return fail(SNMPAPI_MODE_INVALID);
    g_retransmit = mode;
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpGetTimeout(HSNMP_ENTITY h, smiLPTIMETICKS policy, smiLPTIMETICKS actual)
{
    entity_t *e;
    EnterCriticalSection(&g_lock);
    e = h_get(h, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    if (policy) *policy = e->timeout;
    if (actual) *actual = e->timeout;
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetTimeout(HSNMP_ENTITY h, smiTIMETICKS policy)
{
    entity_t *e;
    EnterCriticalSection(&g_lock);
    e = h_get(h, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    e->timeout = policy;
    LeaveCriticalSection(&g_lock);
    logmsg("SnmpSetTimeout(%p, %lu cs)", h, (unsigned long)policy);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpGetRetry(HSNMP_ENTITY h, smiLPUINT32 policy, smiLPUINT32 actual)
{
    entity_t *e;
    EnterCriticalSection(&g_lock);
    e = h_get(h, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    if (policy) *policy = e->retry;
    if (actual) *actual = e->retry;
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetRetry(HSNMP_ENTITY h, smiUINT32 policy)
{
    entity_t *e;
    EnterCriticalSection(&g_lock);
    e = h_get(h, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    e->retry = policy;
    LeaveCriticalSection(&g_lock);
    logmsg("SnmpSetRetry(%p, %lu)", h, (unsigned long)policy);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpConveyAgentAddress(SNMPAPI_STATUS s) { (void)s; return SNMPAPI_SUCCESS; }
SNMPAPI_STATUS WINAPI SnmpSetAgentAddress(LPSTR s) { (void)s; return SNMPAPI_SUCCESS; }

SNMPAPI_STATUS WINAPI SnmpGetVendorInfo(smiLPVENDORINFO vi)
{
    if (!vi) return fail(SNMPAPI_NOOP);
    memset(vi, 0, sizeof(*vi));
    strcpy(vi->vendorName, "vidiem-linux (wsnmp32 livre para Wine)");
    strcpy(vi->vendorContact, "github.com/aragonxpd154");
    strcpy(vi->vendorVersionId, WSNMP_VERSION);
    strcpy(vi->vendorVersionDate, __DATE__);
    vi->vendorEnterprise = 311;
    return SNMPAPI_SUCCESS;
}

/* ------------------------------------------------------------------ */
/* API: inicializacao e sessoes                                         */
/* ------------------------------------------------------------------ */

SNMPAPI_STATUS WINAPI SnmpStartup(smiLPUINT32 major, smiLPUINT32 minor, smiLPUINT32 level,
                                  smiLPUINT32 translate, smiLPUINT32 retransmit)
{
    EnterCriticalSection(&g_lock);
    if (g_startups++ == 0) {
        WSADATA wd;
        const char *lp = getenv("VIDIEM_SNMP_LOG");
        if (lp && *lp && !g_log) g_log = fopen(lp, "a");
        logmsg("==== wsnmp32 livre %s iniciado ====", WSNMP_VERSION);
        WSAStartup(MAKEWORD(2, 2), &wd);
        g_sock = open_udp(0);
        if (g_sock == INVALID_SOCKET) {
            g_startups--;
            LeaveCriticalSection(&g_lock);
            logmsg("ERRO: nao foi possivel criar socket UDP (%d)", WSAGetLastError());
            return fail(SNMPAPI_TL_NOT_AVAILABLE);
        }
        g_stop = 0;
        g_next_reqid = (LONG)(GetTickCount() & 0x7fff) * 1000 + 1;
        g_thread = CreateThread(NULL, 0, worker, NULL, 0, NULL);
    }
    LeaveCriticalSection(&g_lock);
    if (major) *major = 2;
    if (minor) *minor = 0;
    if (level) *level = SNMPAPI_V2_SUPPORT;
    if (translate) *translate = g_translate;
    if (retransmit) *retransmit = g_retransmit;
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpStartupEx(smiLPUINT32 a, smiLPUINT32 b, smiLPUINT32 c, smiLPUINT32 d, smiLPUINT32 e)
{
    return SnmpStartup(a, b, c, d, e);
}

static void free_all_owned(HANDLE session);

SNMPAPI_STATUS WINAPI SnmpCleanup(void)
{
    HANDLE th = NULL;
    EnterCriticalSection(&g_lock);
    if (g_startups <= 0) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_NOT_INITIALIZED); }
    if (--g_startups == 0) {
        unsigned i;
        g_stop = 1;
        th = g_thread; g_thread = NULL;
        LeaveCriticalSection(&g_lock);
        if (th) { WaitForSingleObject(th, 2000); CloseHandle(th); }
        EnterCriticalSection(&g_lock);
        for (i = 1; i < g_nslots; i++)
            if (g_slots[i].type == H_SESSION) free_all_owned(h_make(i, H_SESSION, g_slots[i].gen));
        if (g_sock != INVALID_SOCKET) closesocket(g_sock);
        if (g_trapsock != INVALID_SOCKET) closesocket(g_trapsock);
        g_sock = g_trapsock = INVALID_SOCKET;
        logmsg("==== wsnmp32 finalizado ====");
    }
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpCleanupEx(void) { return SnmpCleanup(); }

HSNMP_SESSION WINAPI SnmpCreateSession(HWND hwnd, UINT msg, SNMPAPI_CALLBACK cb, LPVOID data)
{
    session_t *s;
    HANDLE h;
    if (g_startups <= 0) { g_lasterr = SNMPAPI_NOT_INITIALIZED; return NULL; }
    if (!cb && !hwnd) { g_lasterr = SNMPAPI_HWND_INVALID; return NULL; }
    if (!cb && !IsWindow(hwnd)) { g_lasterr = SNMPAPI_HWND_INVALID; return NULL; }
    s = xcalloc(1, sizeof(*s));
    if (!s) { g_lasterr = SNMPAPI_ALLOC_ERROR; return NULL; }
    s->hwnd = hwnd; s->msg = msg; s->cb = cb; s->cbdata = data;
    EnterCriticalSection(&g_lock);
    h = h_alloc(H_SESSION, s, NULL);
    if (h) g_slots[(ULONG_PTR)h & IDX_MASK].owner = h;
    LeaveCriticalSection(&g_lock);
    if (!h) { free(s); g_lasterr = SNMPAPI_ALLOC_ERROR; return NULL; }
    logmsg("SnmpCreateSession hwnd=%p msg=0x%x cb=%p -> %p", hwnd, msg, cb, h);
    return h;
}

HSNMP_SESSION WINAPI SnmpOpen(HWND hwnd, UINT msg) { return SnmpCreateSession(hwnd, msg, NULL, NULL); }

static void free_obj(unsigned i)
{
    void *o = g_slots[i].obj;
    switch (g_slots[i].type) {
    case H_ENTITY: free(o); break;
    case H_CONTEXT: free(((context_t *)o)->data); free(o); break;
    case H_PDU: pdu_free(o); break;
    case H_VBL: vbl_clear(o); free(o); break;
    case H_SESSION: {
        session_t *s = o;
        while (s->qhead) { qmsg_t *m = s->qhead; s->qhead = m->next; qmsg_free(m); }
        free(s);
        break;
    }
    }
    g_slots[i].type = H_FREE; g_slots[i].obj = NULL; g_slots[i].owner = NULL;
    if (i < g_free_hint) g_free_hint = i;
}

static void free_all_owned(HANDLE session)
{
    unsigned i;
    pending_t **pp = &g_pending;
    reg_t **rp = &g_regs;
    while (*pp) {
        if ((*pp)->session == session) { pending_t *q = *pp; *pp = q->next; free(q->pkt); free(q); }
        else pp = &(*pp)->next;
    }
    while (*rp) {
        if ((*rp)->session == session) { reg_t *q = *rp; *rp = q->next; free(q->oid.ptr); free(q->community.data); free(q); }
        else rp = &(*rp)->next;
    }
    for (i = 1; i < g_nslots; i++)
        if (g_slots[i].type != H_FREE && g_slots[i].type != H_SESSION && g_slots[i].owner == session) free_obj(i);
    i = (ULONG_PTR)session & IDX_MASK;
    if (i && i < g_nslots && g_slots[i].type == H_SESSION) free_obj(i);
}

SNMPAPI_STATUS WINAPI SnmpClose(HSNMP_SESSION hs)
{
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_SESSION_INVALID); }
    free_all_owned(hs);
    LeaveCriticalSection(&g_lock);
    logmsg("SnmpClose %p", hs);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpGetLastError(HSNMP_SESSION hs)
{
    SNMPAPI_STATUS r = g_lasterr;
    EnterCriticalSection(&g_lock);
    if (hs) { session_t *s = h_get(hs, H_SESSION); r = s ? s->lasterr : SNMPAPI_SESSION_INVALID; }
    LeaveCriticalSection(&g_lock);
    return r;
}

/* ------------------------------------------------------------------ */
/* API: entidades e contextos                                           */
/* ------------------------------------------------------------------ */

static void set_err(HSNMP_SESSION hs, SNMPAPI_STATUS e)
{
    session_t *s = h_get(hs, H_SESSION);
    g_lasterr = e;
    if (s) s->lasterr = e;
}

HSNMP_ENTITY WINAPI SnmpStrToEntity(HSNMP_SESSION hs, LPCSTR str)
{
    entity_t *e;
    char host[256];
    const char *colon;
    unsigned short port = 161;
    HANDLE h;
    const char *ap = getenv("VIDIEM_AGENT_PORT");
    if (ap && atoi(ap) > 0) port = (unsigned short)atoi(ap);
    if (!str) { set_err(hs, SNMPAPI_ENTITY_UNKNOWN); return NULL; }
    lstrcpynA(host, str, sizeof(host));
    colon = strchr(host, ':');
    if (colon && !strchr(colon + 1, ':')) { port = (unsigned short)atoi(colon + 1); host[colon - host] = 0; }
    e = xcalloc(1, sizeof(*e));
    if (!e) { set_err(hs, SNMPAPI_ALLOC_ERROR); return NULL; }
    e->addr.sin_family = AF_INET;
    e->addr.sin_port = htons(port ? port : 161);
    e->addr.sin_addr.s_addr = inet_addr(host);
    if (e->addr.sin_addr.s_addr == INADDR_NONE && strcmp(host, "255.255.255.255")) {
        struct hostent *he = gethostbyname(host);
        if (!he || he->h_addrtype != AF_INET) { free(e); set_err(hs, SNMPAPI_ENTITY_UNKNOWN); return NULL; }
        memcpy(&e->addr.sin_addr, he->h_addr_list[0], 4);
    }
    e->version = (g_translate == SNMPAPI_UNTRANSLATED_V2) ? 1 : 0;
    e->timeout = 300;  /* 3 s */
    e->retry = 2;
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); free(e); g_lasterr = SNMPAPI_SESSION_INVALID; return NULL; }
    h = h_alloc(H_ENTITY, e, hs);
    LeaveCriticalSection(&g_lock);
    if (!h) { free(e); set_err(hs, SNMPAPI_ALLOC_ERROR); }
    return h;
}

SNMPAPI_STATUS WINAPI SnmpEntityToStr(HSNMP_ENTITY h, smiUINT32 size, LPSTR str)
{
    entity_t *e;
    char tmp[64];
    smiUINT32 n;
    EnterCriticalSection(&g_lock);
    e = h_get(h, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    lstrcpynA(tmp, inet_ntoa(e->addr.sin_addr), sizeof(tmp));
    LeaveCriticalSection(&g_lock);
    n = (smiUINT32)strlen(tmp) + 1;
    if (!str || size == 0) return fail(SNMPAPI_SIZE_INVALID);
    if (n > size) { memcpy(str, tmp, size - 1); str[size - 1] = 0; g_lasterr = SNMPAPI_OUTPUT_TRUNCATED; return size; }
    memcpy(str, tmp, n);
    return n;
}

SNMPAPI_STATUS WINAPI SnmpFreeEntity(HSNMP_ENTITY h)
{
    EnterCriticalSection(&g_lock);
    if (!h_get(h, H_ENTITY)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    free_obj((ULONG_PTR)h & IDX_MASK);
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetPort(HSNMP_ENTITY h, UINT port)
{
    entity_t *e;
    EnterCriticalSection(&g_lock);
    e = h_get(h, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ENTITY_INVALID); }
    e->addr.sin_port = htons((unsigned short)port);
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

HSNMP_CONTEXT WINAPI SnmpStrToContext(HSNMP_SESSION hs, smiLPCOCTETS str)
{
    context_t *c;
    HANDLE h;
    if (!str) { set_err(hs, SNMPAPI_CONTEXT_INVALID); return NULL; }
    c = xcalloc(1, sizeof(*c));
    if (!c) { set_err(hs, SNMPAPI_ALLOC_ERROR); return NULL; }
    ctx_set(c, str->ptr, str->ptr ? str->len : 0);
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); free(c->data); free(c); g_lasterr = SNMPAPI_SESSION_INVALID; return NULL; }
    h = h_alloc(H_CONTEXT, c, hs);
    LeaveCriticalSection(&g_lock);
    if (!h) { free(c->data); free(c); set_err(hs, SNMPAPI_ALLOC_ERROR); }
    return h;
}

SNMPAPI_STATUS WINAPI SnmpContextToStr(HSNMP_CONTEXT h, smiLPOCTETS out)
{
    context_t *c;
    smiOCTETS src;
    if (!out) return fail(SNMPAPI_NOOP);
    EnterCriticalSection(&g_lock);
    c = h_get(h, H_CONTEXT);
    if (!c) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_CONTEXT_INVALID); }
    src.len = c->len; src.ptr = c->data;
    if (!octets_copy(&src, out)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); }
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpFreeContext(HSNMP_CONTEXT h)
{
    EnterCriticalSection(&g_lock);
    if (!h_get(h, H_CONTEXT)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_CONTEXT_INVALID); }
    free_obj((ULONG_PTR)h & IDX_MASK);
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

/* ------------------------------------------------------------------ */
/* API: varbind lists                                                   */
/* ------------------------------------------------------------------ */

HSNMP_VBL WINAPI SnmpCreateVbl(HSNMP_SESSION hs, smiLPCOID name, smiLPCVALUE value)
{
    vbl_t *l = xcalloc(1, sizeof(*l));
    HANDLE h;
    if (!l) { set_err(hs, SNMPAPI_ALLOC_ERROR); return NULL; }
    if (name && name->len && !vbl_append(l, name, value)) { free(l); set_err(hs, SNMPAPI_ALLOC_ERROR); return NULL; }
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); vbl_clear(l); free(l); g_lasterr = SNMPAPI_SESSION_INVALID; return NULL; }
    h = h_alloc(H_VBL, l, hs);
    LeaveCriticalSection(&g_lock);
    if (!h) { vbl_clear(l); free(l); set_err(hs, SNMPAPI_ALLOC_ERROR); }
    return h;
}

HSNMP_VBL WINAPI SnmpDuplicateVbl(HSNMP_SESSION hs, HSNMP_VBL hv)
{
    vbl_t *src, *l;
    HANDLE h = NULL;
    EnterCriticalSection(&g_lock);
    src = h_get(hv, H_VBL);
    if (!src || !h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); set_err(hs, src ? SNMPAPI_SESSION_INVALID : SNMPAPI_VBL_INVALID); return NULL; }
    l = xcalloc(1, sizeof(*l));
    if (l && vbl_copy(src, l)) h = h_alloc(H_VBL, l, hs);
    else free(l);
    LeaveCriticalSection(&g_lock);
    if (!h) set_err(hs, SNMPAPI_ALLOC_ERROR);
    return h;
}

SNMPAPI_STATUS WINAPI SnmpFreeVbl(HSNMP_VBL h)
{
    EnterCriticalSection(&g_lock);
    if (!h_get(h, H_VBL)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_VBL_INVALID); }
    free_obj((ULONG_PTR)h & IDX_MASK);
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpCountVbl(HSNMP_VBL h)
{
    vbl_t *l;
    int n;
    EnterCriticalSection(&g_lock);
    l = h_get(h, H_VBL);
    n = l ? l->count : -1;
    LeaveCriticalSection(&g_lock);
    if (n < 0) return fail(SNMPAPI_VBL_INVALID);
    if (n == 0) g_lasterr = SNMPAPI_NOOP;
    return (SNMPAPI_STATUS)n;
}

SNMPAPI_STATUS WINAPI SnmpGetVb(HSNMP_VBL h, smiUINT32 index, smiLPOID name, smiLPVALUE value)
{
    vbl_t *l;
    EnterCriticalSection(&g_lock);
    l = h_get(h, H_VBL);
    if (!l) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_VBL_INVALID); }
    if (index < 1 || index > (smiUINT32)l->count) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_INDEX_INVALID); }
    if (name && !oid_copy(&l->items[index - 1].name, name)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); }
    if (value && !value_copy(&l->items[index - 1].value, value)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); }
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetVb(HSNMP_VBL h, smiUINT32 index, smiLPCOID name, smiLPCVALUE value)
{
    vbl_t *l;
    smiUINT32 r;
    EnterCriticalSection(&g_lock);
    l = h_get(h, H_VBL);
    if (!l) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_VBL_INVALID); }
    if (index > (smiUINT32)l->count) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_INDEX_INVALID); }
    if (index == 0) {
        if (!name) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_OID_INVALID); }
        if (!vbl_append(l, name, value)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); }
        r = l->count;
    } else {
        vb_t *vb = &l->items[index - 1];
        if (name) { smiOID n2; if (!oid_copy(name, &n2)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); } free(vb->name.ptr); vb->name = n2; }
        { smiVALUE v2; if (!value_copy(value, &v2)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); } value_free(&vb->value); vb->value = v2; }
        r = index;
    }
    LeaveCriticalSection(&g_lock);
    return r;
}

SNMPAPI_STATUS WINAPI SnmpDeleteVb(HSNMP_VBL h, smiUINT32 index)
{
    vbl_t *l;
    EnterCriticalSection(&g_lock);
    l = h_get(h, H_VBL);
    if (!l) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_VBL_INVALID); }
    if (index < 1 || index > (smiUINT32)l->count) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_INDEX_INVALID); }
    free(l->items[index - 1].name.ptr);
    value_free(&l->items[index - 1].value);
    memmove(&l->items[index - 1], &l->items[index], (l->count - index) * sizeof(vb_t));
    l->count--;
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

/* ------------------------------------------------------------------ */
/* API: PDUs                                                            */
/* ------------------------------------------------------------------ */

HSNMP_PDU WINAPI SnmpCreatePdu(HSNMP_SESSION hs, smiINT type, smiINT32 reqid, smiINT errstat, smiINT errindex, HSNMP_VBL hv)
{
    pdu_t *p;
    HANDLE h;
    switch (type) {
    case SNMP_PDU_GET: case SNMP_PDU_GETNEXT: case SNMP_PDU_RESPONSE: case SNMP_PDU_SET:
    case SNMP_PDU_GETBULK: case SNMP_PDU_INFORM: case SNMP_PDU_TRAP: break;
    default: set_err(hs, SNMPAPI_PDU_INVALID); return NULL;
    }
    p = xcalloc(1, sizeof(*p));
    if (!p) { set_err(hs, SNMPAPI_ALLOC_ERROR); return NULL; }
    p->type = type;
    p->reqid = reqid ? reqid : InterlockedIncrement(&g_next_reqid);
    p->errstat = errstat;
    p->errindex = errindex;
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); free(p); g_lasterr = SNMPAPI_SESSION_INVALID; return NULL; }
    if (hv) {
        vbl_t *l = h_get(hv, H_VBL);
        if (!l) { LeaveCriticalSection(&g_lock); free(p); set_err(hs, SNMPAPI_VBL_INVALID); return NULL; }
        if (!vbl_copy(l, &p->vbl)) { LeaveCriticalSection(&g_lock); free(p); set_err(hs, SNMPAPI_ALLOC_ERROR); return NULL; }
    }
    h = h_alloc(H_PDU, p, hs);
    LeaveCriticalSection(&g_lock);
    if (!h) { pdu_free(p); set_err(hs, SNMPAPI_ALLOC_ERROR); }
    return h;
}

SNMPAPI_STATUS WINAPI SnmpGetPduData(HSNMP_PDU h, smiLPINT type, smiLPINT32 reqid, smiLPINT errstat, smiLPINT errindex, LPHSNMP_VBL hv)
{
    pdu_t *p;
    ULONG_PTR idx = (ULONG_PTR)h & IDX_MASK;
    EnterCriticalSection(&g_lock);
    p = h_get(h, H_PDU);
    if (!p) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_PDU_INVALID); }
    if (type) *type = p->type;
    if (reqid) *reqid = p->reqid;
    if (errstat) *errstat = p->errstat;
    if (errindex) *errindex = p->errindex;
    if (hv) {
        vbl_t *l = xcalloc(1, sizeof(*l));
        *hv = NULL;
        if (l && vbl_copy(&p->vbl, l)) *hv = h_alloc(H_VBL, l, g_slots[idx].owner);
        else free(l);
        if (!*hv) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); }
    }
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpSetPduData(HSNMP_PDU h, const smiINT *type, const smiINT32 *reqid,
                                     const smiINT *nonrep, const smiINT *maxrep, const HSNMP_VBL *hv)
{
    pdu_t *p;
    EnterCriticalSection(&g_lock);
    p = h_get(h, H_PDU);
    if (!p) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_PDU_INVALID); }
    if (type) p->type = *type;
    if (reqid) p->reqid = *reqid;
    if (nonrep) p->errstat = *nonrep;
    if (maxrep) p->errindex = *maxrep;
    if (hv) {
        vbl_t *l = h_get(*hv, H_VBL), nl;
        if (!l) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_VBL_INVALID); }
        if (!vbl_copy(l, &nl)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_ALLOC_ERROR); }
        vbl_clear(&p->vbl);
        p->vbl = nl;
    }
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

HSNMP_PDU WINAPI SnmpDuplicatePdu(HSNMP_SESSION hs, HSNMP_PDU h)
{
    pdu_t *p, *n;
    HANDLE r = NULL;
    EnterCriticalSection(&g_lock);
    p = h_get(h, H_PDU);
    if (p && h_get(hs, H_SESSION) && (n = pdu_dup(p))) { r = h_alloc(H_PDU, n, hs); if (!r) pdu_free(n); }
    LeaveCriticalSection(&g_lock);
    if (!r) set_err(hs, p ? SNMPAPI_ALLOC_ERROR : SNMPAPI_PDU_INVALID);
    return r;
}

SNMPAPI_STATUS WINAPI SnmpFreePdu(HSNMP_PDU h)
{
    EnterCriticalSection(&g_lock);
    if (!h_get(h, H_PDU)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_PDU_INVALID); }
    free_obj((ULONG_PTR)h & IDX_MASK);
    LeaveCriticalSection(&g_lock);
    return SNMPAPI_SUCCESS;
}

/* ------------------------------------------------------------------ */
/* API: envio e recepcao                                                */
/* ------------------------------------------------------------------ */

SNMPAPI_STATUS WINAPI SnmpSendMsg(HSNMP_SESSION hs, HSNMP_ENTITY src, HSNMP_ENTITY dst, HSNMP_CONTEXT ctx, HSNMP_PDU hp)
{
    session_t *s;
    entity_t *e;
    context_t *c, pub = { 6, (BYTE *)"public" };
    pdu_t *p;
    buf_t out = {0};
    int rc;
    (void)src;
    EnterCriticalSection(&g_lock);
    s = h_get(hs, H_SESSION);
    if (!s) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_SESSION_INVALID); }
    e = h_get(dst, H_ENTITY);
    if (!e) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_ENTITY_INVALID); return SNMPAPI_FAILURE; }
    c = ctx ? h_get(ctx, H_CONTEXT) : &pub;
    if (!c) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_CONTEXT_INVALID); return SNMPAPI_FAILURE; }
    p = h_get(hp, H_PDU);
    if (!p) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_PDU_INVALID); return SNMPAPI_FAILURE; }
    if (e->version == 0 && (p->type == SNMP_PDU_GETBULK || p->type == SNMP_PDU_INFORM)) {
        LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_OPERATION_INVALID); return SNMPAPI_FAILURE;
    }
    if (g_sock == INVALID_SOCKET) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_TL_NOT_INITIALIZED); return SNMPAPI_FAILURE; }
    if (!encode_msg(e->version, c, p, &out)) { LeaveCriticalSection(&g_lock); free(out.d); set_err(hs, SNMPAPI_PDU_INVALID); return SNMPAPI_FAILURE; }
    if (out.len > 65000) { LeaveCriticalSection(&g_lock); free(out.d); set_err(hs, SNMPAPI_TL_PDU_TOO_BIG); return SNMPAPI_FAILURE; }
    log_pdu("TX", &e->addr, e->version, p);
    rc = sendto(g_sock, (const char *)out.d, out.len, 0, (struct sockaddr *)&e->addr, sizeof(e->addr));
    if (rc == SOCKET_ERROR) {
        int werr = WSAGetLastError();
        logmsg("   sendto falhou: %d", werr);
        LeaveCriticalSection(&g_lock);
        free(out.d);
        set_err(hs, werr == WSAEHOSTUNREACH || werr == WSAENETUNREACH ? SNMPAPI_TL_UNDELIVERABLE : SNMPAPI_TL_OTHER);
        return SNMPAPI_FAILURE;
    }
    if (p->type == SNMP_PDU_GET || p->type == SNMP_PDU_GETNEXT || p->type == SNMP_PDU_SET ||
        p->type == SNMP_PDU_GETBULK || p->type == SNMP_PDU_INFORM) {
        pending_t *q = xcalloc(1, sizeof(*q));
        if (q) {
            DWORD iv = e->timeout ? e->timeout * 10 : 3000;
            q->session = hs; q->reqid = p->reqid; q->to = e->addr;
            q->pkt = out.d; q->pktlen = out.len; out.d = NULL;
            q->tries_left = (g_retransmit == SNMPAPI_ON) ? (int)e->retry : 0;
            q->interval_ms = iv;
            q->deadline = GetTickCount() + iv;
            q->next = g_pending; g_pending = q;
        }
    }
    LeaveCriticalSection(&g_lock);
    free(out.d);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpRecvMsg(HSNMP_SESSION hs, LPHSNMP_ENTITY src, LPHSNMP_ENTITY dst, LPHSNMP_CONTEXT ctx, LPHSNMP_PDU hp)
{
    session_t *s;
    qmsg_t *m;
    EnterCriticalSection(&g_lock);
    s = h_get(hs, H_SESSION);
    if (!s) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_SESSION_INVALID); }
    m = s->qhead;
    if (!m) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_NOOP); return SNMPAPI_FAILURE; }
    s->qhead = m->next;
    if (!s->qhead) s->qtail = NULL;
    if (src) {
        entity_t *e = xcalloc(1, sizeof(*e));
        if (e) { e->addr = m->from; e->version = m->version; e->timeout = 300; e->retry = 2; }
        *src = e ? h_alloc(H_ENTITY, e, hs) : NULL;
    }
    if (dst) {
        entity_t *e = xcalloc(1, sizeof(*e));
        if (e) { e->addr = m->to; e->version = m->version; e->timeout = 300; e->retry = 2; }
        *dst = e ? h_alloc(H_ENTITY, e, hs) : NULL;
    }
    if (ctx) {
        context_t *c = xcalloc(1, sizeof(*c));
        if (c) { *c = m->community; m->community.data = NULL; m->community.len = 0; }
        *ctx = c ? h_alloc(H_CONTEXT, c, hs) : NULL;
    }
    if (hp) { *hp = h_alloc(H_PDU, m->pdu, hs); if (*hp) m->pdu = NULL; }
    LeaveCriticalSection(&g_lock);
    qmsg_free(m);
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpCancelMsg(HSNMP_SESSION hs, smiINT32 reqid)
{
    pending_t **pp;
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_SESSION_INVALID); }
    for (pp = &g_pending; *pp; pp = &(*pp)->next) {
        if ((*pp)->session == hs && (*pp)->reqid == reqid) {
            pending_t *q = *pp;
            *pp = q->next;
            free(q->pkt); free(q);
            LeaveCriticalSection(&g_lock);
            return SNMPAPI_SUCCESS;
        }
    }
    LeaveCriticalSection(&g_lock);
    set_err(hs, SNMPAPI_PDU_INVALID);
    return SNMPAPI_FAILURE;
}

SNMPAPI_STATUS WINAPI SnmpRegister(HSNMP_SESSION hs, HSNMP_ENTITY src, HSNMP_ENTITY dst, HSNMP_CONTEXT ctx,
                                   smiLPCOID notif, smiUINT32 state)
{
    reg_t *r, **rp;
    entity_t *se;
    context_t *c;
    (void)dst;
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); return fail(SNMPAPI_SESSION_INVALID); }
    se = src ? h_get(src, H_ENTITY) : NULL;
    c = ctx ? h_get(ctx, H_CONTEXT) : NULL;
    if (state == SNMPAPI_OFF) {
        rp = &g_regs;
        while (*rp) {
            r = *rp;
            if (r->session == hs && (!notif || (r->oid.len == notif->len && !memcmp(r->oid.ptr, notif->ptr, notif->len * sizeof(smiUINT32))))) {
                *rp = r->next; free(r->oid.ptr); free(r->community.data); free(r);
            } else rp = &r->next;
        }
        LeaveCriticalSection(&g_lock);
        logmsg("SnmpRegister OFF sessao %p", hs);
        return SNMPAPI_SUCCESS;
    }
    if (!ensure_trapsock()) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_TL_RESOURCE_ERROR); return SNMPAPI_FAILURE; }
    r = xcalloc(1, sizeof(*r));
    if (!r) { LeaveCriticalSection(&g_lock); set_err(hs, SNMPAPI_ALLOC_ERROR); return SNMPAPI_FAILURE; }
    r->session = hs;
    if (se) { r->has_src = 1; r->src = se->addr; }
    if (notif) oid_copy(notif, &r->oid);
    if (c && c->len) ctx_set(&r->community, c->data, c->len);
    r->next = g_regs; g_regs = r;
    LeaveCriticalSection(&g_lock);
    { char o[256]; oid_fmt(&r->oid, o, sizeof(o));
      logmsg("SnmpRegister ON sessao %p filtro-oid=%s origem=%s", hs, r->oid.len ? o : "(todas)", se ? inet_ntoa(se->addr.sin_addr) : "(todas)"); }
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpListen(HSNMP_ENTITY h, SNMPAPI_STATUS st) { (void)h; (void)st; return fail(SNMPAPI_OPERATION_INVALID); }
SNMPAPI_STATUS WINAPI SnmpListenEx(HSNMP_ENTITY h, SNMPAPI_STATUS st, smiUINT32 u) { (void)h; (void)st; (void)u; return fail(SNMPAPI_OPERATION_INVALID); }

SNMPAPI_STATUS WINAPI SnmpEncodeMsg(HSNMP_SESSION hs, HSNMP_ENTITY src, HSNMP_ENTITY dst, HSNMP_CONTEXT ctx, HSNMP_PDU hp, smiLPOCTETS out)
{
    entity_t *e; context_t *c; pdu_t *p; buf_t b = {0};
    (void)src;
    if (!out) return fail(SNMPAPI_NOOP);
    EnterCriticalSection(&g_lock);
    e = h_get(dst, H_ENTITY); c = h_get(ctx, H_CONTEXT); p = h_get(hp, H_PDU);
    if (!h_get(hs, H_SESSION) || !e || !c || !p || !encode_msg(e->version, c, p, &b)) {
        LeaveCriticalSection(&g_lock); free(b.d); return fail(SNMPAPI_OTHER_ERROR);
    }
    LeaveCriticalSection(&g_lock);
    out->ptr = b.d; out->len = b.len;
    return b.len;
}

SNMPAPI_STATUS WINAPI SnmpDecodeMsg(HSNMP_SESSION hs, LPHSNMP_ENTITY src, LPHSNMP_ENTITY dst, LPHSNMP_CONTEXT ctx, LPHSNMP_PDU hp, smiLPCOCTETS in)
{
    int ver; context_t comm; pdu_t *p;
    if (!in || !in->ptr) return fail(SNMPAPI_NOOP);
    if (!decode_msg(in->ptr, in->len, &ver, &comm, &p)) return fail(SNMPAPI_MESSAGE_INVALID);
    EnterCriticalSection(&g_lock);
    if (!h_get(hs, H_SESSION)) { LeaveCriticalSection(&g_lock); free(comm.data); pdu_free(p); return fail(SNMPAPI_SESSION_INVALID); }
    if (src) *src = NULL;
    if (dst) *dst = NULL;
    if (ctx) { context_t *c = xcalloc(1, sizeof(*c)); if (c) { *c = comm; comm.data = NULL; } *ctx = c ? h_alloc(H_CONTEXT, c, hs) : NULL; }
    if (hp) { *hp = h_alloc(H_PDU, p, hs); p = NULL; }
    LeaveCriticalSection(&g_lock);
    free(comm.data); pdu_free(p);
    return SNMPAPI_SUCCESS;
}

/* ------------------------------------------------------------------ */
/* API: utilitarios de OID e descritores                                */
/* ------------------------------------------------------------------ */

SNMPAPI_STATUS WINAPI SnmpFreeDescriptor(smiUINT32 syntax, smiLPOPAQUE d)
{
    (void)syntax;
    if (!d) return fail(SNMPAPI_NOOP);
    free(d->ptr);
    d->ptr = NULL;
    d->len = 0;
    return SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpStrToOid(LPCSTR str, smiLPOID oid)
{
    smiUINT32 tmp[MAXOBJIDSIZE];
    smiUINT32 n = 0;
    const char *p = str;
    if (!str || !oid) return fail(SNMPAPI_OID_INVALID);
    oid->len = 0; oid->ptr = NULL;
    while (*p == ' ') p++;
    if (*p == '.') p++;
    while (*p) {
        unsigned long v = 0;
        if (*p < '0' || *p > '9') return fail(SNMPAPI_OID_INVALID);
        while (*p >= '0' && *p <= '9') { v = v * 10 + (unsigned long)(*p - '0'); p++; }
        if (n >= MAXOBJIDSIZE) return fail(SNMPAPI_OID_INVALID);
        tmp[n++] = (smiUINT32)v;
        if (*p == '.') { p++; if (!*p) break; }
        else if (*p == ' ' || *p == 0) break;
        else return fail(SNMPAPI_OID_INVALID);
    }
    if (n < 2) return fail(SNMPAPI_OID_INVALID);
    oid->ptr = malloc(n * sizeof(smiUINT32));
    if (!oid->ptr) return fail(SNMPAPI_ALLOC_ERROR);
    memcpy(oid->ptr, tmp, n * sizeof(smiUINT32));
    oid->len = n;
    return n;
}

SNMPAPI_STATUS WINAPI SnmpOidToStr(smiLPCOID oid, smiUINT32 size, LPSTR str)
{
    char tmp[MAXOBJIDSTRSIZE + 16];
    smiUINT32 n;
    if (!oid || !oid->ptr || !oid->len) return fail(SNMPAPI_OID_INVALID);
    if (!str || !size) return fail(SNMPAPI_SIZE_INVALID);
    oid_fmt(oid, tmp, sizeof(tmp));
    n = (smiUINT32)strlen(tmp) + 1;
    if (n > size) { memcpy(str, tmp, size - 1); str[size - 1] = 0; g_lasterr = SNMPAPI_OUTPUT_TRUNCATED; return size; }
    memcpy(str, tmp, n);
    return n;
}

SNMPAPI_STATUS WINAPI SnmpOidCopy(smiLPCOID src, smiLPOID dst)
{
    if (!src || !dst) return fail(SNMPAPI_OID_INVALID);
    if (!oid_copy(src, dst)) return fail(SNMPAPI_ALLOC_ERROR);
    return dst->len ? dst->len : SNMPAPI_SUCCESS;
}

SNMPAPI_STATUS WINAPI SnmpOidCompare(smiLPCOID x, smiLPCOID y, smiUINT32 maxlen, smiLPINT result)
{
    smiUINT32 i, lx, ly, lim;
    if (!x || !y || !result) return fail(SNMPAPI_NOOP);
    if (maxlen > MAXOBJIDSIZE) return fail(SNMPAPI_SIZE_INVALID);
    lx = x->len; ly = y->len;
    lim = lx < ly ? lx : ly;
    if (maxlen && maxlen < lim) lim = maxlen;
    for (i = 0; i < lim; i++) {
        if (x->ptr[i] < y->ptr[i]) { *result = -1; return SNMPAPI_SUCCESS; }
        if (x->ptr[i] > y->ptr[i]) { *result = 1; return SNMPAPI_SUCCESS; }
    }
    if (maxlen) {
        smiUINT32 ex = lx < maxlen ? lx : maxlen, ey = ly < maxlen ? ly : maxlen;
        *result = ex < ey ? -1 : (ex > ey ? 1 : 0);
    } else {
        *result = lx < ly ? -1 : (lx > ly ? 1 : 0);
    }
    return SNMPAPI_SUCCESS;
}

/* ------------------------------------------------------------------ */

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
    (void)inst; (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        InitializeCriticalSection(&g_lock);
        DisableThreadLibraryCalls(inst);
    }
    return TRUE;
}
