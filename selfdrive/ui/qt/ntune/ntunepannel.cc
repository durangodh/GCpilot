#include "ntunepannel.h"
#include "ntunewidget.h"
#include <QStandardItemModel>
#include <QList>
#include <array>
#include <tuple>
#include <QHBoxLayout>
#include <QFile>
#include <QStyle>
#include <QScrollArea>
#include <QScroller>
#include <QScrollBar>

#include "selfdrive/ui/qt/offroad/npilot_status.h"

QMap<QString, QString> NTUNE_FILES = {
  { "common", "common.json" },
  { "scc", "scc_v3.json" },
  { "lat_torque", "lat_torque_v4.json" }
};

nTuneMainWidget::nTuneMainWidget(QWidget *parent)
    : QWidget{parent} {

    // Steering's Basic as the phone ROM (selfdrive/controls/ntune.py, torqued useParams): the learned values once
    // learning completes with the switch on, else these
    mainTitles = {tr("Basic"), tr("Basic")};  // Steering, Long control

    mainItems = {
    {
        // Lateral (steering)
        TuneItemInfo(NTUNE_FILES["lat_torque"], "useLiveTorque",
                     tr("Learns the steering force and friction compensation that fit your car while driving. When on, the learned values are used once learning completes."),
                     1.0f, 0.0f, 1.0f, 1.0f, 0)
            .asSwitch().named(tr("Use learned values")),
        TuneItemInfo(NTUNE_FILES["common"], "pathFactor", tr("How much to follow the curve."),
                     0.96f, 0.9f, 1.1f, 0.01f, 2)
            .named(tr("Curve amount"), tr("Turns more. Too high cuts into the inside of the curve."),
                   tr("Turns less. Too low drifts to the outside.")),
        TuneItemInfo(NTUNE_FILES["lat_torque"], "latAccelFactor",
                     tr("How strongly to turn the wheel in curves. A smaller number is stronger."), 2.3f, 0.5f, 4.5f, 0.1f, 2)
            .named(tr("Steering force"), tr("Lighter steering. May turn less in sharp curves."),
                   tr("Stronger steering. Too low can shake or turn too much."))
            .withLearning(),
        TuneItemInfo(NTUNE_FILES["lat_torque"], "friction",
                     tr("Extra force that pulls the car back when it drifts slightly off the lane center."), 0.1f, 0.0f, 0.2f, 0.01f, 3)
            .named(tr("Friction compensation"), tr("Corrects right away. Too high moves in jerks."),
                   tr("Slow to correct, drifts within the lane."))
            .withLearning(),
        TuneItemInfo(NTUNE_FILES["lat_torque"], "angle_deadzone",
                     tr("Differences smaller than this angle are not corrected."), 0.0f, 0.0f, 2.0f, 0.01f, 2, "°")
            .named(tr("Ignore angle"), tr("Less fine shaking, but small offsets are corrected later."),
                   tr("Corrects even small differences right away.")),
    },
    {
        // Longitudinal (speed / braking)
        TuneItemInfo(NTUNE_FILES["scc"], "longActuatorDelay", tr("How early to start accelerating and braking."),
                     0.2f, 0.1f, 1.0f, 0.05f, 2, tr("s"))
            .named(tr("Start early"), tr("Starts earlier. Too high stops and starts too early."),
                   tr("Starts later. Feels rushed after closing in on the lead.")),
        TuneItemInfo(NTUNE_FILES["scc"], "comfortBrake", tr("How hard braking may be."),
                     2.4f, 2.3f, 3.0f, 0.1f, 1)
            .named(tr("Brake strength"), tr("Brakes later and harder."),
                   tr("Brakes earlier and softer, keeping more distance.")),
        TuneItemInfo(NTUNE_FILES["scc"], "stopDistance", tr("The distance to keep behind the lead when stopping."),
                     5.0f, 4.0f, 7.0f, 0.1f, 1, "m")
            .named(tr("Stop distance"), tr("Stops further back."),
                   tr("Stops closer. It may not stop at exactly this distance.")),
        // on request: the start behind a lead in five levels (selfdrive/controls/lib/lead_start.py), read every second
        TuneItemInfo(NTUNE_FILES["scc"], "LeadStartLevel",
                     tr("How quickly the car starts when the lead moves away. 5: at once. Lower waits a little longer (up to 1.2 s) and pushes off more gently. Only for starts behind a lead. Default 3"),
                     3.f, 1.f, 5.f, 1.f, 0)
            .fromParam("LeadStartLevel", 1.f)
            .named(tr("Start behind the lead"), tr("Starts sooner and stronger."), tr("Starts later and more gently.")),
        // on request: section enforcement's catch-up (s20/navi/speed.py section_boost_speed), read every second
        TuneItemInfo(NTUNE_FILES["scc"], "AutoNaviSectionBoost",
                     tr("In section speed enforcement, when the average speed so far is low, speeds up to bring the average up to the limit - 2 km/h by the end. This is how far above the section speed it may go. 0: off."),
                     10.f, 0.f, 30.f, 1.f, 0, " km/h")
            .fromParam("AutoNaviSectionBoost", 1.f)
            .named(tr("Section catch-up"), tr("May go faster to catch up the average."), tr("Catches up less.")),
    },
    };

    // under Steering: Basic, then Camera
    int steer_pages = 1;
    if (isNpilotOS()) {
        // modeld shows the model the road from the comma 4's camera position (selfdrive/controls/ntune.py cameraOffset)
        mainTitles.insert(1, tr("Camera"));  // "CameraOffset" did not fit
        mainItems.insert(1, {
            TuneItemInfo(NTUNE_FILES["common"], "cameraOffset",
                         tr("Corrects how far the phone is mounted to the side of the car's center."),
                         0.0f, -20.0f, 20.0f, 0.5f, 1, "cm")
                .withButtons(tr("◀ Car to the left"), tr("Car to the right ▶"), true)
                .named(tr("Car position"), tr("The car keeps further left."), tr("The car keeps further right.")),
        });
        steer_pages = 2;
    }

    // moved from Options on request: the distance button's following times (TFollowGap1..4), Params in 0.01 that the
    // phone ROM's planner reads every second (longitudinal_planner_np.py); on request each its own sub page under Long control: Basic (the three above), TFollow,
    // and Curve; the top accel is the phone ROM's Hyundai gas limits by speed (CarInterface.get_pid_accel_limits), not tuned
    QList<TuneItemInfo> gap_items;
    const std::array<float, 4> gap_defaults = {1.00f, 1.20f, 1.50f, 1.80f};  // the phone ROM's
    for (int i = 0; i < 4; ++i) {
        gap_items.append(
            TuneItemInfo(NTUNE_FILES["scc"], QString("TFollowGap%1").arg(i + 1),
                         tr("The following time at the distance button's gap %1.").arg(i + 1),
                         gap_defaults[i], 0.4f, 3.0f, 0.05f, 2, tr("s"))
                .fromParam(QString("TFollowGap%1").arg(i + 1), 100.f)
                .named(tr("Following time · gap %1").arg(i + 1), tr("Keeps further back from the lead."),
                       tr("Follows the lead closer.")));
    }
    // on request a Curve page too: the nav route's curve speed and the lowest curve speed (moved from the NOO panel);
    // the planner reads them every second. The curve slowdown choice (moved from Options), as the phone ROM: 0 basic
    // (the driving model slows for curves itself, with the phone ROM's curve offset), 1 map near a maneuver, 2 map
    const QList<TuneItemInfo> curve_items = {
        TuneItemInfo(NTUNE_FILES["scc"], "CurveSpeedMode",
                     tr("openpilot longitudinal control only. Basic: as the phone ROM, the driving model slows for curves itself and a sharp curve ahead adds a little braking; the set speed is not lowered. Map near maneuvers: also lowers the set speed to the nav route's curve speed, only within 500 m before or after a turn, fork, tollgate or the destination. Map: the nav route's curve speed while it guides you to a destination."),
                     0.f, 0.f, 2.f, 1.f, 0)
            .fromParam("CurveSpeedMode", 1.f)
            .withChoices({tr("Basic"), tr("Map near maneuvers"), tr("Map")})
            .named(tr("Curve slowdown by")),
        TuneItemInfo(NTUNE_FILES["scc"], "CurveExtraBrake",
                     tr("How much braking a sharp curve ahead adds to the driving model's own (every Curve slowdown by choice). 0: none, only the model slows for curves: brake yourself if it comes in too fast. Default 0.5"),
                     0.5f, 0.f, 0.5f, 0.1f, 1, " m/s²")
            .fromParam("CurveExtraBrake", 100.f)
            .named(tr("Sharp curve extra braking"), tr("Slows down more for sharp curves."), tr("Slows down less for sharp curves.")),
        TuneItemInfo(NTUNE_FILES["scc"], "MapTurnSpeedFactor",
                     tr("% of the speed worked out from the nav route's curve (Curve slowdown by Map near maneuvers or Map)."),
                     90.f, 50.f, 150.f, 5.f, 0, " %")
            .fromParam("MapTurnSpeedFactor", 1.f)
            .named(tr("Route curve speed"), tr("Faster through route curves."), tr("Slower through route curves.")),
        TuneItemInfo(NTUNE_FILES["scc"], "AutoCurveSpeedLowerLimit", tr("The curve slowdown does not go below this."),
                     30.f, 5.f, 80.f, 5.f, 0, " km/h")
            .fromParam("AutoCurveSpeedLowerLimit", 1.f)
            .named(tr("Lowest curve speed"), tr("Keeps more speed in sharp curves."), tr("May slow down more in sharp curves.")),
    };
    mainTitles << "TFollow" << tr("Curve");  // on request by their Params keys, Curve
    mainItems << gap_items << curve_items;

    // 색: 아스팔트 회색 바탕, 노란 중앙선 강조(nTune 안내 페이지와 같은 톤)
    setAttribute(Qt::WA_StyledBackground, true);
    setStyleSheet(QString(R"(
        * { color: #eef1f4; font-size: 40px; }
        nTuneMainWidget { background-color: #1d2126; border-radius: 30px; }
        QLabel#ntHeader { color: #f4c21b; font-size: 40px; font-weight: 700; padding-left: 12px; }
        QListView { background-color: transparent; border: none; font-size: 44px; font-weight: 600; }
        QListView::item { padding: 22px 22px; border-radius: 20px; color: #9aa4b0; }
        QListView::item:selected { background-color: #2f353c; color: #eef1f4; }
        TuneChip { background-color: #262b31; border: 3px solid #262b31; border-radius: 22px; }
        TuneChip[selected="true"] { background-color: #2f353c; border-color: #f4c21b; }
        QLabel#chipName { font-size: 33px; font-weight: 700; color: #cdd3da; }
        QLabel#chipKey { font-family: "@MONO@"; font-size: 35px; color: #f4c21b; }
        QLabel#chipValue { font-family: "@MONO@"; font-size: 42px; font-weight: 600; }
        QLabel#chipValue[accent="true"] { color: #f4c21b; }
        QLabel#chipDot { background-color: #f4c21b; border-radius: 8px; }
        nTuneWidget { background-color: #262b31; border-radius: 26px; }
        QLabel#title { font-size: 54px; font-weight: 700; }
        QLabel#key { font-family: "@MONO@"; font-size: 46px; color: #f4c21b; }
        QLabel#desc { font-size: 43px; color: #d5dbe2; }
        QLabel#tagUp, QLabel#tagDown { font-size: 33px; font-weight: 700; border-radius: 22px; padding: 6px 12px; }
        QLabel#tagUp { background-color: #f4c21b; color: #22272d; }
        QLabel#tagDown { background-color: #3a4149; }
        QLabel#hint { font-size: 39px; color: #cdd3da; }
        QLabel#live { font-size: 36px; color: #9aa4b0; background-color: #1d2126; border-radius: 16px; padding: 14px 20px; }
        QLabel#bigValue { font-family: "@MONO@"; font-size: 120px; font-weight: 600; }
        QLabel#unit { font-size: 44px; color: #9aa4b0; padding-bottom: 14px; }
        QLabel#def { font-size: 39px; color: #9aa4b0; }
        QLabel#def[changed="true"] { color: #f4c21b; }
        QPushButton#adj, QPushButton#adjBig { background-color: #3a4149; border: none; border-radius: 26px; font-weight: 700; }
        QPushButton#adj { font-size: 35px; padding: 0 8px; }
        QPushButton#adjBig { font-size: 80px; font-weight: 500; }
        QPushButton#adj:pressed, QPushButton#adjBig:pressed { background-color: #f4c21b; color: #22272d; }
        QPushButton#step { font-family: "@MONO@"; font-size: 36px; color: #9aa4b0; background-color: transparent;
                           border: 2px solid #3a4149; border-radius: 26px; padding: 8px 22px; }
        QPushButton#step:checked { border-color: #f4c21b; color: #f4c21b; }
        QPushButton#reset { background-color: transparent; border: none; color: #9aa4b0; font-size: 39px; text-decoration: underline; padding: 6px; }
        QLabel#swLabel { font-size: 46px; font-weight: 700; }
        QLabel#progText { font-size: 36px; color: #9aa4b0; }
        QLabel#progPct { font-family: "@MONO@"; font-size: 36px; }
        QLabel#using { font-size: 39px; color: #cdd3da; }
    )").replace("@MONO@", ntuneMonoFamily()));

    QHBoxLayout *layout = new QHBoxLayout(this);
    layout->setContentsMargins(20, 24, 24, 24);
    layout->setSpacing(20);

    auto left = new QVBoxLayout();
    left->setSpacing(18);
    auto header = new QLabel("NTUNE");
    header->setObjectName("ntHeader");
    left->addWidget(header);

    // headings over their sub pages (" └ " as the Options sub rows); a tap on a heading opens its first page
    QList<std::tuple<QString, int, int>> groups;
    if (steer_pages > 0) groups.append({tr("Steering"), 0, steer_pages});
    groups.append({tr("Long control"), steer_pages, (int)mainTitles.size() - steer_pages});  // Basic, TFollow, Curve
    auto model = new QStandardItemModel(this);
    for (const auto &[heading_text, first, count] : groups) {
        auto heading = new QStandardItem(heading_text);
        heading->setData(-1, Qt::UserRole);
        heading->setFlags(Qt::ItemIsEnabled);
        model->appendRow(heading);
        for (int i = first; i < first + count; ++i) {
            auto row = new QStandardItem(" └ " + mainTitles[i]);
            row->setData(i, Qt::UserRole);
            model->appendRow(row);
        }
    }
    listView = new QListView();
    listView->setModel(model);
    listView->setSelectionMode(QAbstractItemView::SingleSelection);
    listView->setEditTriggers(QAbstractItemView::NoEditTriggers);
    listView->setSpacing(4);
    listView->setFocusPolicy(Qt::NoFocus);
    listView->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    listView->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    listView->setCurrentIndex(model->index(1, 0));  // the first heading's first page
    left->addWidget(listView, 1);

    stackedWidget = new QStackedWidget;
    foreach (auto items, mainItems) {
        stackedWidget->addWidget(new nTunePannel(items));
    }

    layout->addLayout(left, 0);
    listView->setFixedWidth(350);
    layout->addWidget(stackedWidget, 1);

    QObject::connect(listView->selectionModel(), &QItemSelectionModel::currentChanged,
                     [=](const QModelIndex &current, const QModelIndex &) {
                         const int page = current.data(Qt::UserRole).toInt();
                         if (page >= 0) stackedWidget->setCurrentIndex(page);
                     });
    QObject::connect(listView, &QListView::clicked, [=](const QModelIndex &index) {
        if (index.data(Qt::UserRole).toInt() < 0) {  // a heading: its first page
            const QModelIndex basic = model->index(index.row() + 1, 0);
            listView->setCurrentIndex(basic);
        }
    });
}

TuneChip::TuneChip(const TuneItemInfo &item, QWidget *parent) : QFrame(parent) {
    auto v = new QVBoxLayout(this);
    v->setContentsMargins(18, 12, 18, 12);
    v->setSpacing(4);
    auto name = new QLabel(item.name.isEmpty() ? item.key : item.name);
    name->setObjectName("chipName");
    auto key = new QLabel(item.key);
    key->setObjectName("chipKey");
    value = new QLabel("--");
    value->setObjectName("chipValue");
    for (auto l : {name, key, value}) {
        l->setAttribute(Qt::WA_TransparentForMouseEvents);
        v->addWidget(l);
    }
    dot = new QLabel(this);
    dot->setObjectName("chipDot");
    dot->setFixedSize(16, 16);
    dot->setAttribute(Qt::WA_TransparentForMouseEvents);
    dot->hide();
    setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
}

void TuneChip::setSelected(bool selected) {
    setProperty("selected", selected);
    style()->unpolish(this);
    style()->polish(this);
}

void TuneChip::setValue(const QString &text, bool accent, bool changed) {
    value->setText(text);
    value->setProperty("accent", accent);
    value->style()->unpolish(value);
    value->style()->polish(value);
    dot->setVisible(changed);
}

void TuneChip::resizeEvent(QResizeEvent *event) {
    QFrame::resizeEvent(event);
    dot->move(width() - 34, 18);
}

void TuneChip::mouseReleaseEvent(QMouseEvent *event) {
    if (rect().contains(event->pos())) emit clicked();
    QFrame::mouseReleaseEvent(event);
}

nTunePannel::nTunePannel(QList<TuneItemInfo>& items, QWidget *parent)
    : QWidget{parent} {

    QVBoxLayout *layout = new QVBoxLayout(this);
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(20);

    // 항목 칩 줄: 넓으면(영어 등) 이 줄만 가로로 밀어서 본다
    auto chipBox = new QWidget();
    chipBox->setAttribute(Qt::WA_StyledBackground, true);
    chipBox->setStyleSheet("background-color: transparent;");
    auto chipRow = new QHBoxLayout(chipBox);
    chipRow->setContentsMargins(0, 0, 0, 0);
    chipRow->setSpacing(16);
    chipScroll = new QScrollArea();
    chipScroll->setWidget(chipBox);
    chipScroll->setWidgetResizable(true);
    chipScroll->setFrameShape(QFrame::NoFrame);
    chipScroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    chipScroll->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    chipScroll->setStyleSheet("QScrollArea { background-color: transparent; }");
    chipScroll->viewport()->setStyleSheet("background-color: transparent;");
    QScroller::grabGesture(chipScroll->viewport(), QScroller::LeftMouseButtonGesture);
    stackedWidget = new QStackedWidget;

    for (int i = 0; i < items.size(); i++) {
        auto chip = new TuneChip(items[i]);
        auto detail = new nTuneWidget(items[i]);
        connect(detail, &nTuneWidget::displayChanged, chip, &TuneChip::setValue);
        connect(chip, &TuneChip::clicked, [=]() { select(i); });
        detail->reload();  // 칩 연결 뒤 첫 값을 보낸다
        chips.append(chip);
        chipRow->addWidget(chip, 1);
        stackedWidget->addWidget(detail);
    }
    // 항목이 적으면 칩이 너무 넓어지지 않게
    for (int i = items.size(); i < 5; i++) chipRow->addStretch(1);

    layout->addWidget(chipScroll);
    layout->addWidget(stackedWidget, 1);
    select(0);
}

void nTunePannel::showEvent(QShowEvent *event) {
    QWidget::showEvent(event);
    // 스타일(글자 크기)이 적용된 뒤의 칩 높이로 칩 줄 높이를 맞춘다
    chipScroll->setFixedHeight(chipScroll->widget()->sizeHint().height());
}

void nTunePannel::select(int index) {
    stackedWidget->setCurrentIndex(index);
    for (int i = 0; i < chips.size(); i++) chips[i]->setSelected(i == index);
    // 페이지를 넘기면 칩 줄도 그 항목이 보이게 밀어 준다
    if (index >= 0 && index < chips.size()) {
        QScroller::scroller(chipScroll->viewport())->ensureVisible(QRectF(chips[index]->geometry()), 24, 0, 250);
    }
}
