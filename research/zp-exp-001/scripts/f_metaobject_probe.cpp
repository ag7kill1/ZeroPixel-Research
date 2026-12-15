// ZP-EXP-001 / Experiment F: Qt Meta-Object availability probe.
// Introspects the *static* meta-object of QAction in this process only.
// No target process is touched; no pixels; no injection.
#include <QAction>
#include <QMetaMethod>
#include <QMetaObject>
#include <QMetaProperty>
#include <cstdio>

int main() {
    const QMetaObject &mo = QAction::staticMetaObject;
    std::printf("class=%s\n", mo.className());
    std::printf("properties=%d methods=%d\n", mo.propertyCount(), mo.methodCount());

    std::printf("-- properties --\n");
    for (int i = 0; i < mo.propertyCount(); ++i) {
        QMetaProperty p = mo.property(i);
        std::printf("  %-24s type=%-12s read=%d write=%d\n", p.name(),
                    p.typeName() ? p.typeName() : "?", p.isReadable(), p.isWritable());
    }

    std::printf("-- signals/slots --\n");
    int sig = 0, slot = 0;
    for (int i = 0; i < mo.methodCount(); ++i) {
        QMetaMethod m = mo.method(i);
        if (m.methodType() == QMetaMethod::Signal) {
            ++sig;
        } else if (m.methodType() == QMetaMethod::Slot) {
            ++slot;
        }
    }
    std::printf("signals=%d slots=%d\n", sig, slot);

    const QMetaObject *s = mo.superClass();
    while (s) {
        std::printf("super=%s\n", s->className());
        s = s->superClass();
    }
    return 0;
}
