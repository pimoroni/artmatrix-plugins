# Wall Calendar

See today's agenda and choose how many upcoming days to show on the Art Matrix. Rotate through up to three calendars, each with an optional display title. Demo mode starts enabled and works offline.

![Wall Calendar demo](thumbnail.png)

## Get started

1. In Art Matrix settings, open **Discover more plugins**, install **Wall Calendar**, and enable it.
2. Open **Wall Calendar** settings. Paste a direct `https://` or `webcal://` iCalendar subscription URL and turn off **Demo mode**. For Google Calendar, copy **Secret address in iCal format** under **Integrate calendar**.
3. Fill in **Calendar 2** and **Calendar 3** as needed. Add a short **Display title** to any calendar to show it on its agenda pages.
4. Under **Display**, choose 1–30 **Upcoming days** and a **Page transition**. The defaults are six days after today and a horizontal slide.

Set your time zone in Art Matrix settings. The plugin refreshes each read-only feed about every five minutes while active. Each saved URL adds one calendar to the rotation and stays on the matrix. Long event titles wrap onto two smaller lines. Each feed can be up to 32 MiB.

For USB testing, upload the `wall_calendar` folder to `/lib/plugins/` with Thonny, reboot, and enable the plugin.

HTTPS verification uses the [Mozilla CA bundle distributed by curl](https://curl.se/docs/caextract.html) under the [Mozilla Public License 2.0](https://www.mozilla.org/MPL/2.0/).
