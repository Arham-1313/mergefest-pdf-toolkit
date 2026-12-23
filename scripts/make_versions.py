"""Regenerate the labelled notices in backend/tests/versions/.

    pip install fpdf2 pillow pypdfium2 pypdf pikepdf pytesseract "Django>=4.1"
    python scripts/make_versions.py --hindi-font Lohit-Devanagari.ttf --chromium chromium

They measure how well duplicates and revisions are found (see
backend/tests/test_version_accuracy.py). Every notice is invented.

The notices are in families. Each has an original and some of: the same file
again, the same notice exported again, a scan of it, one or more revisions,
next year's copy, and other notices from the same office on the same
letterhead. manifest.json says which is which. Each notice names the one it
is a version of, so the label of every pair follows from that.

texts.json has the text pdf_toolkit read from each PDF, the scans' through
Tesseract, so the tests use real OCR output without needing Tesseract.
"""

# The notices are easier to read with their sentences on one line.
# ruff: noqa: E501

import argparse
import io
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

import pypdfium2
from make_samples import CREATED, FOOTER, Notice
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "backend" / "tests" / "versions"
PDFS = OUT / "pdfs"

MESS = "Office of the Dean of Students' Welfare"
HOSTEL = "Office of the Chief Warden"
ACAD = "Academic Affairs Office"
LIB = "Mahatma Gandhi Central Library"
SPORTS = "Institute Sports Council"
HOSP = "Institute Hospital"

# A notice is (id, kind, of, title, uploaded, changes). `kind` is original,
# same-file, export, scan, revision, next-year or other; `of` is the notice
# it's a version of. `changes` replaces parts of the family's text.
FAMILIES = [
    dict(
        name="hostel-fee",
        tune=True,
        office=HOSTEL,
        ref="CW/FEE/2026/77",
        date="1 December 2026",
        title="Hostel fee for Spring 2026-27",
        paras=[
            "All residents of the bhawans are informed that the hostel fee for the Spring Semester "
            "of the session 2026-27 is to be paid online between {start} and {end}.",
            "The fee can be paid through the student portal by net banking, debit card or UPI. "
            "Cash and cheques will not be accepted at the bhawan offices.",
            "A fine of Rs. {fine} per day will be charged after the last date. Residents who do not pay by "
            "the end of January will not be allotted a room for the semester.",
            "Residents who have applied for a fee waiver should send a copy of their application "
            "to the bhawan office before the last date.",
        ],
        table=[
            ["Item", "Amount (Rs.)"],
            ["Room rent", "4,500"],
            ["Mess advance", "{mess}"],
            ["Electricity and water", "3,200"],
        ],
        values=dict(start="10 December", end="31 December", fine="50", mess="18,000"),
        items=[
            ("hostel-fee", "original", None, None, "2026-12-01", {}),
            ("hostel-fee-again", "same-file", "hostel-fee", "Hostel fee notice", "2026-12-03", {}),
            ("hostel-fee-export", "export", "hostel-fee", None, "2026-12-04", {}),
            (
                "hostel-fee-scan",
                "scan",
                "hostel-fee",
                "Hostel fee (scanned copy)",
                "2026-12-05",
                {},
            ),
            (
                "hostel-fee-r1",
                "revision",
                "hostel-fee",
                "Revised: Hostel fee for Spring 2026-27",
                "2026-12-09",
                dict(date="9 December 2026", values=dict(end="7 January")),
            ),
            (
                "hostel-fee-r2",
                "revision",
                "hostel-fee-r1",
                "Revised: Hostel fee for Spring 2026-27",
                "2026-12-20",
                dict(date="19 December 2026", values=dict(end="7 January", mess="17,500")),
            ),
            (
                "hostel-fee-2027",
                "next-year",
                None,
                "Hostel fee for Spring 2027-28",
                "2027-12-02",
                dict(date="2 December 2027", ref="CW/FEE/2027/81", swap=[("2026-27", "2027-28")]),
            ),
        ],
    ),
    dict(
        name="mess-timings",
        tune=True,
        office=MESS,
        ref="DOSW/MESS/2026/14",
        date="14 September 2026",
        title="Mess timings during mid-semester examinations",
        paras=[
            "The timings of all bhawan messes will change during the {exam} examinations of the "
            "Autumn Semester 2026, from {start} to {end}, as given below.",
            "Breakfast will be served early so that students can reach the examination halls on time. "
            "Packed breakfast can be collected from the mess counter on request.",
            "Students are requested to carry their identity cards. Guests will not be allowed "
            "in the messes on these days.",
            "The usual timings will be followed again after the examinations are over. "
            "Suggestions can be given to the mess secretary of the bhawan.",
        ],
        table=[
            ["Meal", "Timings"],
            ["Breakfast", "6:30 am to 8:30 am"],
            ["Lunch", "12:15 pm to 2:15 pm"],
            ["Dinner", "{dinner}"],
        ],
        values=dict(
            exam="mid-semester",
            start="21 September",
            end="26 September",
            dinner="7:30 pm to 9:30 pm",
        ),
        items=[
            ("mess-mid", "original", None, None, "2026-09-14", {}),
            (
                "mess-mid-r1",
                "revision",
                "mess-mid",
                "Mess timings during mid-semester examinations",
                "2026-09-17",
                dict(date="17 September 2026", values=dict(dinner="7:15 pm to 9:45 pm")),
            ),
            (
                "mess-mid-scan",
                "scan",
                "mess-mid-r1",
                "Mess timings (scan)",
                "2026-09-18",
                dict(date="17 September 2026", values=dict(dinner="7:15 pm to 9:45 pm")),
            ),
            (
                "mess-end",
                "other",
                None,
                "Mess timings during end-semester examinations",
                "2026-11-16",
                dict(
                    date="16 November 2026",
                    ref="DOSW/MESS/2026/19",
                    values=dict(exam="end-semester", start="23 November", end="4 December"),
                ),
            ),
            (
                "mess-end-r1",
                "revision",
                "mess-end",
                "Revised: Mess timings during end-semester examinations",
                "2026-11-20",
                dict(
                    date="20 November 2026",
                    ref="DOSW/MESS/2026/21",
                    values=dict(exam="end-semester", start="23 November", end="7 December"),
                ),
            ),
            (
                "mess-2027",
                "next-year",
                None,
                None,
                "2027-09-13",
                dict(
                    date="13 September 2027",
                    ref="DOSW/MESS/2027/12",
                    swap=[("2026", "2027")],
                    values=dict(start="20 September", end="25 September"),
                ),
            ),
        ],
    ),
    dict(
        name="library-hours",
        tune=True,
        office=LIB,
        ref="MGCL/2026/41",
        date="10 November 2026",
        title="Library hours during examinations",
        paras=[
            "The library will stay open for longer from {start} until the end of the examinations "
            "of the Autumn Semester 2026.",
            "The reading halls on the ground floor and the first floor will be open round the clock. "
            "The issue counter will close at {counter} every day, Sundays included.",
            "Students must carry their identity cards and keep their bags at the property counter. "
            "Food is not allowed inside the reading halls.",
            "Seats cannot be reserved. Books left on an empty seat for more than thirty minutes "
            "will be collected by the staff.",
        ],
        values=dict(start="16 November", counter="9 pm"),
        items=[
            ("library", "original", None, None, "2026-11-10", {}),
            ("library-export", "export", "library", "Library hours during exams", "2026-11-11", {}),
            (
                "library-r1",
                "revision",
                "library",
                "Corrigendum: Library hours during examinations",
                "2026-11-13",
                dict(
                    date="13 November 2026",
                    ref="MGCL/2026/43",
                    values=dict(counter="11 pm"),
                    extra="This is in supersession of notice No. MGCL/2026/41 dated 10 November 2026.",
                ),
            ),
            (
                "library-2027",
                "next-year",
                None,
                None,
                "2027-11-09",
                dict(date="9 November 2027", ref="MGCL/2027/38", swap=[("2026", "2027")]),
            ),
        ],
    ),
    dict(
        name="room-lists",
        tune=True,
        office=HOSTEL,
        ref="CW/ROOMS/2026/30",
        date="6 July 2026",
        title="Room allotment for first year students, Part 1",
        paras=[
            "The rooms allotted to first year students for the session 2026-27 in {bhawan} are "
            "displayed on the notice board of the bhawan and on the student portal.",
            "Students should report to the bhawan office between 9 am and 5 pm with their admission "
            "letter, two photographs and the receipt of the hostel fee.",
            "Rooms cannot be exchanged in the first month. Requests on medical grounds should be "
            "given to the warden in writing with a certificate from the Institute Hospital.",
            "Furniture in the room should be checked on the first day and anything broken "
            "reported to the caretaker, otherwise its cost will be charged to the resident.",
        ],
        values=dict(bhawan="Rajendra Bhawan"),
        items=[
            ("rooms-1", "original", None, None, "2026-07-06", {}),
            # The same reference number, but both lists are valid.
            (
                "rooms-2",
                "other",
                None,
                "Room allotment for first year students, Part 2",
                "2026-07-08",
                dict(date="8 July 2026", values=dict(bhawan="Kasturba Bhawan")),
            ),
            ("rooms-1-scan", "scan", "rooms-1", "rooms rajendra scan", "2026-07-09", {}),
        ],
    ),
    dict(
        name="registration-hi",
        tune=True,
        hindi=True,
        office=ACAD,
        ref="AAO/REG/2026/52",
        date="4 दिसंबर 2026",
        title="वसंत सत्र 2026-27 के लिए पंजीकरण",
        paras=[
            "सभी विद्यार्थियों को सूचित किया जाता है कि वसंत सत्र 2026-27 के लिए पंजीकरण {start} से "
            "{end} तक छात्र पोर्टल पर किया जाएगा।",
            "पंजीकरण से पहले विद्यार्थी अपनी सभी बकाया फीस जमा कर दें। जिन विद्यार्थियों की फीस बाकी "
            "है उनका पंजीकरण स्वीकार नहीं किया जाएगा।",
            "देर से पंजीकरण करने पर {fine} रुपये का विलंब शुल्क देना होगा। विषयों का चयन अपने "
            "सलाहकार की सहमति से ही करें।",
            "अधिक जानकारी के लिए कार्यालय में सुबह दस बजे से शाम पाँच बजे के बीच संपर्क करें।",
        ],
        values=dict(start="28 दिसंबर", end="2 जनवरी", fine="500"),
        items=[
            ("registration-hi", "original", None, None, "2026-12-04", {}),
            ("registration-hi-export", "export", "registration-hi", None, "2026-12-05", {}),
            (
                "registration-hi-r1",
                "revision",
                "registration-hi",
                "संशोधित: वसंत सत्र 2026-27 के लिए पंजीकरण",
                "2026-12-12",
                dict(date="12 दिसंबर 2026", values=dict(end="5 जनवरी")),
            ),
            (
                "registration-hi-2027",
                "next-year",
                None,
                "वसंत सत्र 2027-28 के लिए पंजीकरण",
                "2027-12-03",
                dict(date="3 दिसंबर 2027", ref="AAO/REG/2027/49", swap=[("2026-27", "2027-28")]),
            ),
        ],
    ),
    dict(
        name="convocation",
        tune=True,
        office=ACAD,
        ref="AAO/CONV/2026/9",
        date="1 September 2026",
        title="Registration for the Convocation 2026",
        paras=[
            "Students who have completed the requirements of their degree by 31 July 2026 can "
            "register for the Convocation 2026 on the student portal until {end}.",
            "The convocation will be held in the Convocation Hall at {time}. Graduating students "
            "should be seated half an hour before it begins.",
            "Each student can bring two guests. Entry passes will be given at the Academic Affairs "
            "Office on the two days before the convocation on showing the identity card.",
            "Degrees of students who cannot attend will be sent by post to the address given "
            "at the time of registration.",
        ],
        values=dict(end="15 September", time="10 am"),
        items=[
            ("convocation", "original", None, None, "2026-09-01", {}),
            (
                "convocation-r1",
                "revision",
                "convocation",
                "Revised: Registration for the Convocation 2026",
                "2026-09-08",
                dict(
                    date="8 September 2026", ref="AAO/CONV/2026/12", values=dict(end="22 September")
                ),
            ),
            (
                "convocation-r2",
                "revision",
                "convocation-r1",
                "Second revision: Registration for the Convocation 2026",
                "2026-09-14",
                dict(
                    date="14 September 2026",
                    ref="AAO/CONV/2026/12",
                    values=dict(end="22 September", time="11 am"),
                ),
            ),
            (
                "convocation-r2-again",
                "same-file",
                "convocation-r2",
                "Convocation registration",
                "2026-09-15",
                {},
            ),
            (
                "convocation-2027",
                "next-year",
                None,
                "Registration for the Convocation 2027",
                "2027-09-02",
                dict(date="2 September 2027", ref="AAO/CONV/2027/8", swap=[("2026", "2027")]),
            ),
        ],
    ),
    dict(
        name="sports-timings",
        tune=True,
        office=SPORTS,
        ref="ISC/2026-27",
        date="2 November 2026",
        title="Winter timings of the swimming pool",
        paras=[
            "The {place} will be open from {time} on all working days from 9 November 2026 until "
            "further notice.",
            "Students should carry their identity cards and enter their names in the register at "
            "the gate. Sports shoes should be left at the counter where asked.",
            "Members should follow the instructions of the coach on duty. Anyone found damaging "
            "the equipment will be asked to pay for it.",
            "On Sundays and institute holidays the facility will be closed for cleaning and repair.",
        ],
        values=dict(place="swimming pool", time="4 pm to 7 pm"),
        items=[
            # The reference is on every notice of this office, so it proves nothing.
            ("sports-pool", "original", None, None, "2026-11-02", {}),
            (
                "sports-gym",
                "other",
                None,
                "Winter timings of the gymnasium",
                "2026-11-03",
                dict(date="3 November 2026", values=dict(place="gymnasium")),
            ),
            (
                "sports-pool-r1",
                "revision",
                "sports-pool",
                "Revised: Winter timings of the swimming pool",
                "2026-11-12",
                dict(date="12 November 2026", values=dict(time="3 pm to 6 pm")),
            ),
        ],
    ),
    # Notices with a title that says nothing, and a closing they all share.
    dict(
        name="all-residents",
        tune=True,
        office=HOSTEL,
        ref="CW/GEN/2026/54",
        date="3 August 2026",
        title="Notice for all residents",
        paras=[
            "{subject}",
            "Residents are requested to cooperate with the staff of the bhawan. Anyone who does not "
            "follow these instructions will be fined as per the rules of the hostels.",
            "For any difficulty please contact the caretaker between 9 am and 5 pm, or write to the "
            "warden. Complaints can also be registered on the student portal.",
        ],
        values=dict(
            subject="The rooms will be sprayed against mosquitoes on 8 August 2026. Please cover food and "
            "drinking water, take clothes off the lines and keep the windows closed for two hours."
        ),
        items=[
            ("residents-spray", "original", None, None, "2026-08-03", {}),
            # A revision of a notice that was never uploaded.
            (
                "residents-cycles",
                "other",
                None,
                "Revised: Notice for all residents",
                "2026-08-12",
                dict(
                    date="12 August 2026",
                    ref="CW/GEN/2026/57",
                    values=dict(
                        subject="Bicycles without a registration sticker will be removed from the stands on "
                        "20 August 2026. Stickers can be collected from the security office with the identity card."
                    ),
                ),
            ),
            # The office forgot to change the reference number of the first one.
            (
                "residents-heaters",
                "other",
                None,
                None,
                "2026-10-26",
                dict(
                    date="26 October 2026",
                    values=dict(
                        subject="Room heaters and immersion rods are not allowed in the rooms in the winter of 2026. "
                        "Hot water will be available in the bathrooms from 5 am to 9 am every day."
                    ),
                ),
            ),
        ],
    ),
    # --- Not used to choose the threshold ---
    dict(
        name="winter-vacation",
        tune=False,
        office=HOSTEL,
        ref="CW/VAC/2026/63",
        date="20 November 2026",
        title="Winter vacation: leaving the bhawans",
        paras=[
            "The winter vacation will be from {start} to {end}. Residents going home should lock "
            "their rooms, switch off all appliances and leave their address at the bhawan office.",
            "Residents who wish to stay during the vacation should apply to the warden by "
            "30 November 2026 with the consent of their supervisor.",
            "Only two messes will stay open during the vacation. The charges will be added to "
            "the mess bill for the month of January.",
            "Bicycles should be parked in the stand behind the bhawan. The institute will not be "
            "responsible for valuables left in the rooms.",
        ],
        values=dict(start="7 December", end="27 December"),
        items=[
            ("vacation", "original", None, None, "2026-11-20", {}),
            ("vacation-export", "export", "vacation", None, "2026-11-20", {}),
            ("vacation-scan", "scan", "vacation", "Scan0031", "2026-11-23", {}),
            (
                "vacation-r1",
                "revision",
                "vacation",
                "Winter vacation: leaving the bhawans (revised)",
                "2026-11-25",
                dict(date="25 November 2026", values=dict(end="29 December")),
            ),
            (
                "vacation-2027",
                "next-year",
                None,
                None,
                "2027-11-19",
                dict(date="19 November 2027", ref="CW/VAC/2027/58", swap=[("2026", "2027")]),
            ),
        ],
    ),
    dict(
        name="opd",
        tune=False,
        office=HOSP,
        ref="IH/OPD/2026/22",
        date="28 December 2026",
        title="Outpatient timings from January 2027",
        paras=[
            "The outpatient department of the Institute Hospital will follow the timings below "
            "from 1 January 2027 to 30 June 2027.",
            "Registration closes half an hour before the end of each session. Emergency cases "
            "will be seen at any time of the day.",
            "Students should bring their medical booklet and identity card. Reports of blood tests "
            "can be collected from the laboratory on the next working day.",
            "The dental clinic works by appointment only. Appointments can be taken at the "
            "reception or by calling the hospital.",
        ],
        table=[
            ["Session", "Timings"],
            ["Morning", "8:30 am to 12:30 pm"],
            ["Evening", "{evening}"],
        ],
        values=dict(evening="4:00 pm to 6:00 pm"),
        items=[
            ("opd", "original", None, None, "2026-12-28", {}),
            # Its date is in another year than the original's.
            (
                "opd-r1",
                "revision",
                "opd",
                "Revised: Outpatient timings from January 2027",
                "2027-01-04",
                dict(
                    date="4 January 2027",
                    ref="IH/OPD/2027/1",
                    values=dict(evening="5:00 pm to 7:00 pm"),
                ),
            ),
            (
                "opd-r1-scan",
                "scan",
                "opd-r1",
                "Outpatient timings",
                "2027-01-05",
                dict(
                    date="4 January 2027",
                    ref="IH/OPD/2027/1",
                    values=dict(evening="5:00 pm to 7:00 pm"),
                ),
            ),
            (
                "opd-2028",
                "next-year",
                None,
                "Outpatient timings from January 2028",
                "2027-12-28",
                dict(date="28 December 2027", ref="IH/OPD/2027/25", swap=[("2027", "2028")]),
            ),
        ],
    ),
    dict(
        name="scholarship",
        tune=False,
        office=MESS,
        ref="DOSW/SCH/2026/35",
        date="5 October 2026",
        title="Merit-cum-means scholarship 2026-27",
        paras=[
            "Applications are invited for the merit-cum-means scholarship for the session 2026-27 "
            "from students of the second, third and fourth years.",
            "The income of the family should be below Rs. 5,00,000 a year and the CGPA should be "
            "7.0 or more. Students who already get another scholarship cannot apply.",
            "The form should be filled on the student portal by {end}, with the income certificate "
            "and the mark sheet of the last semester.",
            "A list of the selected students will be put up on the noticeboard in the last week "
            "of November. Incomplete applications will not be considered.",
        ],
        values=dict(end="25 October"),
        items=[
            ("scholarship", "original", None, None, "2026-10-05", {}),
            (
                "scholarship-r1",
                "revision",
                "scholarship",
                "Last date extended: scholarship forms",
                "2026-10-22",
                dict(
                    date="22 October 2026",
                    values=dict(end="5 November"),
                    extra="The last date has been extended at the request of the students.",
                ),
            ),
            (
                "scholarship-r2",
                "revision",
                "scholarship-r1",
                "Amended: Merit-cum-means scholarship 2026-27",
                "2026-11-03",
                dict(date="3 November 2026", values=dict(end="12 November")),
            ),
            # Same office and form, another scholarship.
            (
                "scholarship-sports",
                "other",
                None,
                "Sports scholarship 2026-27",
                "2026-10-06",
                dict(
                    date="6 October 2026",
                    ref="DOSW/SCH/2026/36",
                    swap=[("merit-cum-means", "sports")],
                ),
            ),
            (
                "scholarship-2027",
                "next-year",
                None,
                "Merit-cum-means scholarship 2027-28",
                "2027-10-04",
                dict(date="4 October 2027", ref="DOSW/SCH/2027/33", swap=[("2026-27", "2027-28")]),
            ),
        ],
    ),
    dict(
        name="water-supply-mixed",
        tune=False,
        hindi=True,
        office=HOSTEL,
        ref="CW/MNT/2026/88",
        date="8 October 2026",
        title="Water supply / पानी की आपूर्ति: Govind Bhawan",
        paras=[
            "Water supply in {bhawan} will be closed on {day} October 2026 from 10 am to 4 pm for the "
            "cleaning of the overhead tanks. Residents are requested to store water in advance.",
            "{bhawan} में पानी की टंकियों की सफाई के कारण {day} अक्टूबर 2026 को सुबह 10 बजे से शाम 4 बजे तक "
            "पानी की आपूर्ति बंद रहेगी। कृपया पहले से पानी भरकर रख लें।",
            "Drinking water will be available at the mess during this time. For any difficulty "
            "please contact the caretaker of the bhawan.",
            "इस दौरान पीने का पानी मेस में उपलब्ध रहेगा। किसी भी असुविधा के लिए भवन के केयरटेकर से संपर्क करें।",
        ],
        values=dict(bhawan="Govind Bhawan", day="11"),
        items=[
            ("water-govind", "original", None, None, "2026-10-08", {}),
            (
                "water-govind-r1",
                "revision",
                "water-govind",
                "संशोधित / Revised: Water supply / पानी की आपूर्ति: Govind Bhawan",
                "2026-10-10",
                dict(date="10 October 2026", values=dict(day="13")),
            ),
            (
                "water-govind-scan",
                "scan",
                "water-govind-r1",
                "water supply scan",
                "2026-10-10",
                dict(date="10 October 2026", values=dict(day="13")),
            ),
            (
                "water-cautley",
                "other",
                None,
                "Water supply / पानी की आपूर्ति: Cautley Bhawan",
                "2026-10-08",
                dict(ref="CW/MNT/2026/89", values=dict(bhawan="Cautley Bhawan")),
            ),
        ],
    ),
    dict(
        name="fee-hi",
        tune=False,
        hindi=True,
        office=HOSTEL,
        ref="CW/MESS/2026/70",
        date="2 नवंबर 2026",
        title="मेस शुल्क जमा करने की सूचना",
        paras=[
            "सभी छात्रावासियों को सूचित किया जाता है कि नवंबर 2026 का मेस शुल्क {end} तक ऑनलाइन जमा करना "
            "अनिवार्य है।",
            "शुल्क छात्र पोर्टल पर नेट बैंकिंग, डेबिट कार्ड या यूपीआई से जमा किया जा सकता है। कार्यालय में "
            "नकद राशि स्वीकार नहीं की जाएगी।",
            "अंतिम तिथि के बाद प्रतिदिन {fine} रुपये का जुर्माना लगेगा। छुट्टी पर गए विद्यार्थी अपनी "
            "छूट का आवेदन वार्डन को पहले से दें।",
            "किसी भी त्रुटि की सूचना भवन कार्यालय को एक सप्ताह के भीतर लिखित रूप में दी जानी चाहिए।",
        ],
        values=dict(end="15 नवंबर", fine="20"),
        items=[
            ("fee-hi", "original", None, None, "2026-11-02", {}),
            ("fee-hi-again", "same-file", "fee-hi", "मेस शुल्क", "2026-11-03", {}),
            (
                "fee-hi-r1",
                "revision",
                "fee-hi",
                None,
                "2026-11-09",
                dict(date="9 नवंबर 2026", values=dict(end="20 नवंबर")),
            ),
        ],
    ),
    dict(
        name="workshop",
        tune=False,
        office=LIB,
        ref="MGCL/WS/2026/5",
        date="3 August 2026",
        title="Workshop on using online journals",
        paras=[
            "The library will hold a workshop on using online journals and databases on {day} August "
            "2026 in the seminar room on the second floor.",
            "The session will show how to search for papers, save references and get articles that "
            "the library does not subscribe to. It is open to all students.",
            "Those who wish to attend should fill the form on the library website. There are "
            "sixty seats, given in the order of registration.",
            "Participants should bring a laptop with the institute wireless network set up. "
            "Tea will be served at the end of the session.",
        ],
        values=dict(day="12"),
        items=[
            ("workshop", "original", None, None, "2026-08-03", {}),
            # Held again: the same title and text, and both are valid.
            (
                "workshop-again",
                "other",
                None,
                None,
                "2026-08-17",
                dict(date="17 August 2026", ref="MGCL/WS/2026/8", values=dict(day="26")),
            ),
            (
                "workshop-scan",
                "scan",
                "workshop",
                "Workshop on using online journals",
                "2026-08-05",
                {},
            ),
        ],
    ),
    dict(
        name="library-notice",
        tune=False,
        office=LIB,
        ref="MGCL/GEN/2026/17",
        date="7 September 2026",
        title="Library notice",
        paras=[
            "{subject}",
            "The library staff will help anyone who has a question. Please write to the help desk "
            "or visit the issue counter on the ground floor on any working day.",
            "Users are requested to keep silence in the reading halls and to switch their mobile "
            "phones to silent mode. Identity cards must be shown on demand.",
        ],
        values=dict(
            subject="All books issued for the Autumn Semester 2026 should be returned by 11 December. A fine "
            "of two rupees a day will be charged for each book returned late."
        ),
        items=[
            ("library-books", "original", None, None, "2026-09-07", {}),
            (
                "library-printing",
                "other",
                None,
                "Revised: Library notice",
                "2026-09-21",
                dict(
                    date="21 September 2026",
                    ref="MGCL/GEN/2026/19",
                    values=dict(
                        subject="The printers on the first floor have been moved to the basement from September 2026. "
                        "Printing costs one rupee a page and is paid with the smart card."
                    ),
                ),
            ),
            (
                "library-thesis",
                "other",
                None,
                None,
                "2026-10-05",
                dict(
                    date="5 October 2026",
                    values=dict(
                        subject="Theses submitted before 2026 can now be read only in the reference section. Research "
                        "scholars should apply to the librarian for a copy of any chapter."
                    ),
                ),
            ),
        ],
    ),
]


PAGE = """<!DOCTYPE html><html lang="hi"><meta charset="utf-8"><title>{title}</title><style>
@font-face {{ font-family: Hindi; src: url("{font}"); }}
@page {{ size: A4; margin: 20mm 22mm; }}
body {{ font: {size}pt/1.5 Hindi; }} header, h1 {{ text-align: center; font-size: 1.1em; }}
.ref {{ display: flex; justify-content: space-between; }} footer {{ font-size: 0.7em; }}
</style><header>Indian Institute of Technology Roorkee<br>{office}</header>
<p class="ref"><span>No. {ref}</span><span>Dated: {date}</span></p><h1>{heading}</h1>
{body}<p style="text-align: right">Sd/-</p><footer>{footer}</footer></html>"""


def print_hindi(browser, font, size, office, ref, date, title, heading, paras):
    """Print a notice with Hindi from Chromium. fpdf2 can draw Hindi, but the
    text read back has stray characters that differ from file to file."""
    page = PAGE.format(
        font=Path(font).resolve().as_uri(),
        size=size,
        office=office,
        ref=ref,
        date=date,
        title=title,
        heading=heading,
        footer=FOOTER,
        body="".join(f"<p>{p}</p>" for p in paras),
    )
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder, "notice.html"), Path(folder, "notice.pdf")
        source.write_text(page, encoding="utf-8")
        subprocess.run(
            [
                browser,
                "--headless",
                "--no-sandbox",
                "--allow-file-access-from-files",
                "--no-pdf-header-footer",
                f"--user-data-dir={folder}/profile",
                f"--print-to-pdf={target}",
                source.as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return target.read_bytes()


def content(family, item):
    """The reference, date, title, paragraphs and table of one notice."""
    _, _, _, title, _, changes = item
    values = {**family["values"], **changes.get("values", {})}

    def fill(text):
        text = text.format(**values)
        for old, new in changes.get("swap", []):
            text = text.replace(old, new)
        return text

    paras = [fill(p) for p in family["paras"]]
    if "extra" in changes:
        paras.append(changes["extra"])
    table = [[fill(cell) for cell in row] for row in family.get("table", [])]
    return (
        changes.get("ref", family["ref"]),
        changes.get("date", family["date"]),
        title or family["title"],
        paras,
        table,
    )


def draw(family, item, args):
    kind = item[1]
    ref, date, title, paras, table = content(family, item)
    # Exported again: larger text, so the lines break in other places.
    size = 12.5 if kind == "export" else 11
    # A copy has the notice's own heading, whatever the upload was called.
    heading = family["title"] if kind in ("scan", "export") else title
    if family.get("hindi"):
        return print_hindi(
            args.chromium, args.hindi_font, size, family["office"], ref, date, title, heading, paras
        )
    pdf = Notice(family["office"])
    pdf.set_title(title)
    if kind == "export":
        pdf.set_creator("Another program")
    pdf.add_page()
    pdf.ref_line(ref, date)
    pdf.heading(heading)
    for para in paras:
        pdf.set_font("Helvetica", "", size)
        pdf.multi_cell(0, size * 0.55, para, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2.5)
    if table:
        pdf.grid(table, (60, 60))
    pdf.signature("Sd/-", family["office"].replace("Office of the ", ""))
    return bytes(pdf.output())


def scan(pdf_bytes, seed):
    """Print and scan it: a slightly turned, grey, noisy picture."""
    rng = random.Random(seed)
    page = pypdfium2.PdfDocument(pdf_bytes)[0].render(scale=150 / 72).to_pil().convert("L")
    page = page.rotate(rng.uniform(-0.8, 0.8), fillcolor=255, resample=Image.BICUBIC)
    page = page.filter(ImageFilter.GaussianBlur(0.6))
    noise = Image.frombytes("L", page.size, rng.randbytes(page.width * page.height))
    page = Image.blend(page, noise, 0.10)
    data = io.BytesIO()
    page.save(data, "JPEG", quality=40)
    pdf = Notice("")
    pdf.header = pdf.footer = lambda: None
    pdf.set_auto_page_break(False)
    pdf.set_creation_date(CREATED)
    pdf.add_page()
    pdf.image(io.BytesIO(data.getvalue()), 0, 0, 210, 297)
    return bytes(pdf.output())


def read(path):
    """The text pdf_toolkit stores for a PDF."""
    from pdf_toolkit.extraction import _extract

    result = _extract(path.read_bytes())
    if result.ocr_unavailable:
        sys.exit(f"The scans need OCR: {result.ocr_unavailable}")
    return [{"text": page.text, "source": str(page.source)} for page in result.pages]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--hindi-font", required=True, help="A TrueType font with Devanagari")
    parser.add_argument("--chromium", required=True, help="Chromium or Chrome, to print Hindi")
    args = parser.parse_args()

    sys.path.insert(0, str(ROOT / "backend"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")
    import django

    django.setup()

    PDFS.mkdir(parents=True, exist_ok=True)
    notices, texts, files = [], {}, {}
    for family in FAMILIES:
        for item in family["items"]:
            id_, kind, of, title, uploaded, _ = item
            if kind == "same-file":
                files[id_] = files[of]
            else:
                data = draw(family, item, args)
                if kind == "scan":
                    data = scan(data, id_)
                path = PDFS / f"{id_}.pdf"
                path.write_bytes(data)
                files[id_] = path.name
                texts[path.name] = read(path)
            notices.append(
                {
                    "id": id_,
                    "family": family["name"],
                    "tune": family["tune"],
                    "kind": kind,
                    "of": of,
                    "title": title or family["title"],
                    "uploaded": uploaded,
                    "file": files[id_],
                }
            )
    for path in PDFS.glob("*.pdf"):
        if path.name not in texts:
            path.unlink()
    for name, data in (("manifest.json", notices), ("texts.json", texts)):
        text = json.dumps(data, ensure_ascii=False, indent=1)
        (OUT / name).write_text(text + "\n", encoding="utf-8")
    print(f"{len(notices)} notices, {len(texts)} PDFs")


if __name__ == "__main__":
    main()
