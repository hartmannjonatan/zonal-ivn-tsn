#include <omnetpp.h>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>
#include <string>
#include <vector>
#include "inet/clock/contract/IClock.h"
#include "inet/clock/model/SettableClock.h"

using namespace omnetpp;
using namespace inet;

class ClockPrecisionProbe : public cSimpleModule, public cListener
{
    struct ClockRef { std::string name; IClock *corrected; IClock *freeClock; };
    std::vector<ClockRef> clocks;
    std::ofstream out;
    cMessage *timer = nullptr;
    uint64_t sequence = 0;
    simtime_t interval;
    simtime_t stopAt;

    static void writeRaw(std::ostream& stream, simtime_raw_t raw)
    {
        stream << static_cast<int64_t>(raw);
    }

    static cModule *resolveSubmodulePath(cModule *root, const std::string& path)
    {
        cModule *current = root;
        std::istringstream parts(path);
        std::string part;
        while (std::getline(parts, part, '.')) {
            if (!current || part.empty())
                return nullptr;
            current = current->getSubmodule(part.c_str());
        }
        return current;
    }

    void writeRow(const char *kind, const std::string& emitter, const char *signalName,
                  bool signalIsTime, simtime_t signalTime, double signalDouble)
    {
        // Snapshot native fixed-point values and subtract before any textual conversion.
        const simtime_t now = simTime();
        const auto hpc = clocks.front().corrected->getClockTime();
        std::vector<clocktime_t> corrected;
        std::vector<clocktime_t> free;
        std::vector<clocktime_t> offsets;
        corrected.reserve(clocks.size());
        free.reserve(clocks.size());
        offsets.reserve(clocks.size());
        for (const auto& c : clocks) {
            const clocktime_t value = c.corrected->getClockTime();
            corrected.push_back(value);
            free.push_back(c.freeClock->getClockTime());
            offsets.push_back(value - hpc);
        }

        out << sequence++ << ',' << getSimulation()->getEventNumber() << ',';
        writeRaw(out, now.raw());
        out << ',' << SimTime::getScaleExp() << ',' << now.str() << ',' << kind << ',' << emitter << ',' << signalName << ',';
        if (signalIsTime)
            writeRaw(out, signalTime.raw());
        out << ',';
        if (!signalIsTime)
            out << std::setprecision(std::numeric_limits<double>::max_digits10) << signalDouble;
        out << ',' << (signalIsTime ? "simtime_raw" : "double") << ',';
        for (size_t i = 0; i < clocks.size(); ++i) {
            writeRaw(out, corrected[i].raw()); out << ',';
            writeRaw(out, free[i].raw()); out << ',';
            writeRaw(out, offsets[i].raw()); out << ',';
        }
        out << '\n';
        // Periodic flushes bound crash loss without forcing a filesystem sync
        // for every 1 ms sample or every gPTP correction event.
        if ((sequence & 4095) == 0)
            out.flush();
    }

  protected:
    int numInitStages() const override { return NUM_INIT_STAGES; }

    void initialize(int stage) override
    {
        // Match RealClockTraceProbe: resolve network nodes only after the
        // complete inherited ZonalIVN submodule tree has been initialized.
        if (stage != INITSTAGE_LAST)
            return;
        interval = SimTime(par("sampleInterval"));
        stopAt = SimTime(par("stopAt"));
        out.open(par("outputFile").stringValue(), std::ios::out | std::ios::trunc);
        if (!out) throw cRuntimeError("Cannot open clock precision audit output file");
        out << "sequence,event_number,simtime_raw,simtime_scale_exp,simtime_exact_s,record_kind,emitter,signal,signal_value_raw,signal_value_double,signal_value_type";
        const char *names[] = {"HPC", "CSW", "Z1.ZSW", "Z2.ZSW", "Z3.ZSW"};
        auto root = getParentModule();
        for (auto name : names) {
            std::string path = std::string(name) + ".clock";
            // Resolve each child explicitly. findModuleByPath() interprets paths
            // relative to the component context differently across OMNeT++ APIs;
            // these are known direct/nested submodule paths in ZonalIVN.
            auto module = resolveSubmodulePath(root, path);
            auto corrected = dynamic_cast<IClock *>(module);
            auto settable = dynamic_cast<SettableClock *>(module);
            if (!module)
                throw cRuntimeError("Clock precision target path not found: %s under %s", path.c_str(), root->getFullPath().c_str());
            if (!corrected || !settable)
                throw cRuntimeError("Clock precision target %s has NED type %s but is not both IClock and SettableClock",
                                    module->getFullPath().c_str(), module->getNedTypeName());
            clocks.push_back({name, corrected, settable->getUnderlyingClock()});
            out << ',' << name << "_clock_raw," << name << "_free_raw," << name << "_offset_from_HPC_raw";
            module->subscribe(registerSignal("timeChanged"), this);
            module->subscribe(registerSignal("oscillatorCompensationChanged"), this);
        }
        out << '\n';
        timer = new cMessage("clockAuditPeriodicSample");
        scheduleAt(simTime() + interval, timer);
    }

    void handleMessage(cMessage *msg) override
    {
        if (msg != timer) throw cRuntimeError("Unexpected message in ClockPrecisionProbe");
        writeRow("periodic", "-", "-", false, SIMTIME_ZERO, 0.0);
        if (simTime() + interval <= stopAt) scheduleAt(simTime() + interval, timer);
    }

    void receiveSignal(cComponent *source, simsignal_t signal, const SimTime& value, cObject *) override
    {
        writeRow("signal", source->getFullPath(), getSignalName(signal), true, value, 0.0);
    }

    void receiveSignal(cComponent *source, simsignal_t signal, double value, cObject *) override
    {
        writeRow("signal", source->getFullPath(), getSignalName(signal), false, SIMTIME_ZERO, value);
    }

    void finish() override { if (out.is_open()) out.close(); }
    ~ClockPrecisionProbe() override { cancelAndDelete(timer); }
};

Define_Module(ClockPrecisionProbe);
