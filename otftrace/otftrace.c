/* otftrace - emulator-only LD_PRELOAD library that makes HmiMain3D's OTF trace visible.
 *
 * Stock HMI traces go through libBMWOTFapi.so.3 to the BMWOTFagent, which forwards them to a BMW viewer that
 * also sets the per-scope trace levels. Without the viewer every scope stays at its compiled default and the
 * pad generator's trace/warning lines are never produced. This library interposes:
 *   - the OTF_CppScopeEntry constructor: keeps the real layout, skips agent registration, forces the level byte
 *     (scope+20) to OTFTRACE_LEVEL (0x04 trace | 0x20 warning | 0x40 console by default);
 *   - OTF_trace / OTF_traceV / OTF_error / OTF_warning: append "T|W|E [scope] text" lines to OTFTRACE_FILE.
 * The file is capped at OTFTRACE_MAX bytes. Never use on the car: it only exists for the emulator HMI restart
 * (devtools/nbtdev/nbt_dev.py preloads /dev/shmem/libotftrace.so when it is present).
 */
typedef __builtin_va_list va_list;
#define va_start __builtin_va_start
#define va_end __builtin_va_end

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

extern int open(const char *path, int flags, ...);
extern int write(int fd, const void *buf, unsigned len);
extern int vsnprintf(char *buf, unsigned long size, const char *fmt, va_list ap);
extern int snprintf(char *buf, unsigned long size, const char *fmt, ...);

#ifndef OTFTRACE_LEVEL
#define OTFTRACE_LEVEL 0x64
#endif
#define OTFTRACE_FILE "/dev/shmem/otf.log"
#define OTFTRACE_MAX (16u * 1024u * 1024u)

/* QNX 6.5 open() flags */
#define Q_O_WRONLY 0x0001
#define Q_O_APPEND 0x0008
#define Q_O_CREAT 0x0100

typedef struct {
    u32 id;
    const char *name;
    u32 a, b;
    u16 c, d;
    u8 lvl;
} scope_t;

static int g_fd = -1;
static u32 g_written;

static int has_prefix(const char *s, const char *p)
{
    while (*p)
        if (*s++ != *p++)
            return 0;
    return 1;
}

/* Periodic or per-frame scopes that would flood the file without telling anything about generation. */
static int noisy(const char *name)
{
    static const char *const kNoisy[] = {"HmiBase_CHmiTimer", "HmiBase_ProfTime", "CHmiResourceManager",
                                         "HmiPerformanceMonitor", "Hmi_Ines_textureCreate", "CommonAPI_", 0};
    for (unsigned i = 0; kNoisy[i]; i++)
        if (has_prefix(name, kNoisy[i]))
            return 1;
    return 0;
}

static void emit(char kind, const scope_t *s, const char *msg)
{
    const char *name = "?";
    if ((unsigned long)s > 0x1000 && s->name && (unsigned long)s->name > 0x1000)
        name = s->name;
    if (kind == 'T' && noisy(name))
        return;
    if (g_fd < 0)
        g_fd = open(OTFTRACE_FILE, Q_O_WRONLY | Q_O_APPEND | Q_O_CREAT, 0644);
    if (g_fd < 0 || g_written >= OTFTRACE_MAX)
        return;
    char line[512];
    int n = snprintf(line, sizeof line, "%c [%s] %s\n", kind, name, msg ? msg : "(null)");
    if (n <= 0)
        return;
    if ((unsigned)n >= sizeof line) {
        n = sizeof line - 1;
        line[n - 1] = '\n';
    }
    write(g_fd, line, (unsigned)n);
    g_written += (u32)n;
}

void *_ZN17OTF_CppScopeEntryC2EPKch(scope_t *t, const char *name, u8 lvl)
{
    t->id = 0;
    t->name = name;
    t->a = t->b = 0;
    t->c = t->d = 0;
    t->lvl = (u8)((lvl & ~3) | OTFTRACE_LEVEL);
    return t;
}

void *_ZN17OTF_CppScopeEntryC1EPKch(scope_t *t, const char *name, u8 lvl)
{
    return _ZN17OTF_CppScopeEntryC2EPKch(t, name, lvl);
}

/* Scope use guards: the real ones look up the agent registration, which our scopes do not have. */
void *_ZN15OTF_CppScopeUseC1EPK17tagOTF_ScopeEntry(void **t, void *s)
{
    *t = s;
    return t;
}

void *_ZN15OTF_CppScopeUseC2EPK17tagOTF_ScopeEntry(void **t, void *s)
{
    *t = s;
    return t;
}

void *_ZN15OTF_CppScopeUseD1Ev(void *t)
{
    return t;
}

void *_ZN15OTF_CppScopeUseD2Ev(void *t)
{
    return t;
}

int OTF_traceV(scope_t *s, const char *fmt, va_list ap)
{
    char text[400];
    vsnprintf(text, sizeof text, fmt, ap);
    text[sizeof text - 1] = 0;
    emit('T', s, text);
    return 0;
}

int OTF_trace(scope_t *s, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    OTF_traceV(s, fmt, ap);
    va_end(ap);
    return 0;
}

int OTF_error(scope_t *s, const char *msg)
{
    emit('E', s, msg);
    return 0;
}

int OTF_warning(scope_t *s, const char *msg)
{
    emit('W', s, msg);
    return 0;
}
