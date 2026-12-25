REDOW - get back your own deleted files from an Android phone
==============================================================

WHAT IT DOES
- Looks in the places where Android keeps deleted or hidden copies: the phone's
  trash, the gallery trash, thumbnails, WhatsApp sent and status media, and app caches.
- Shows the files for the year you pick (2026 by default), with name, type, size and date.
- Copies only the files you tick to a folder on this PC. Each copy is checked for the same size.
  Files that were in the trash get their original name back where the name could be read.
- Live connection status: the window shows whether the phone is Connected (with its model
  name), Disconnected, Unauthorized (allow USB debugging on the phone), or No adb found.
  It updates by itself when you plug the phone in or out, so you do not need to restart.
  Scan and recover buttons turn on only while the phone is connected.
- Picture preview: click a picture in the list to see it on the right. PNG and GIF show
  without anything extra. JPG and WEBP need Pillow (the launcher tries to add it once).
  A picture still on the phone is copied to a temporary folder first, only for the preview.
- "Open folder" buttons open the folder you recovered to, or the deep scan folder.
- "Phone me wapas daalo": pick recovered files on this PC and copy them back to a folder
  on the phone (default /sdcard/Pictures/Redow-Recovered/). Files with the same name already
  there are kept; the copy gets a new name such as "photo (2).jpg". Each copy is checked by size
  on the phone, and the phone's gallery is asked to index it.
- Deep scan (second tab): reads a full disk image file (for example a copy of an SD card)
  and saves the JPG, PNG, PDF and MP4 files it can find by their file signature.
  The image file itself is never changed. Saved files have no original names.
- Nothing is deleted on the phone. Redow reads the phone, copies files from it, and only adds
  files when you choose "Phone me wapas daalo". It never overwrites a file on the phone.

WHAT YOU NEED
- A Windows PC.
- Python 3 from python.org (the standard installer includes the window part, tkinter).
  Tick "Add python.exe to PATH" during install.
- Android platform tools (adb). Download "SDK Platform-Tools for Windows" from
  developer.android.com, unzip it, and put the "platform-tools" folder next to redow.py,
  so that platform-tools\adb.exe exists.
- A data USB cable (not a charge-only cable).
- Optional, for JPG and WEBP previews: Pillow. The launcher tries "pip install pillow" once,
  quietly. If it did not work, open a command window and run: pip install pillow

STEPS ON THE PHONE (first time only)
1. Settings > About phone > tap "Build number" 7 times (menu names differ by brand).
2. Settings > System > Developer options > turn on "USB debugging".
3. Plug the phone into the PC. On the phone, tap "Allow" on the USB debugging prompt
   and tick "Always allow from this computer".
4. Choose "File transfer" on the phone's USB notification if it asks.

HOW TO RUN
- Double-click run_redow.bat (or run "python redow.py" in a command window).
- Phone recovery tab: the status badge at the top shows the phone state. Click "1. Check phone",
  then "2. Scan phone" (type the year first), tick the files you want (click the Pick column),
  choose the folder under "Save to", and click "3. Recover checked files".
- To put recovered files back on the phone, use the "Put back on phone" row at the bottom of the tab.
- Command mode (no window), from a command window in this folder:
    python redow.py devices
    python redow.py scan --year 2026
    python redow.py recover --year 2026 --out "C:\Users\you\Desktop\Recovered" --all
    python redow.py recover --year 2026 --out "C:\Users\you\Desktop\Recovered" --pick 1,3,5
    python redow.py carve "D:\card-copy.img" "C:\Users\you\Desktop\Carved"

HONEST LIMITS
- Without root, Redow can only see what Android lets a PC read over USB. Files that were
  deleted for good (emptied from the trash, or removed by an app) are usually gone and
  cannot be recovered this way. Redow cannot promise to find a file.
- It only checks the known places. A file saved somewhere else on the phone will not show up.
- Newer Android versions limit what USB can read, so some folders may be empty or missing.
- Previews of big pictures (over 30 MB) are not shown; recover them and open them on the PC.
- Putting files back on the phone uses the same USB connection. The gallery may take a minute
  to show them. The phone's own storage rules apply, so a folder the phone blocks cannot be used.
- The deep scan works on an image file only. A drive letter such as E: is refused, because
  reading a live card that way can damage it. Make an image copy first with a disk-imaging tool.
- Carved files have no names and can be partly broken, especially videos. Each video that
  could not be checked to its end is counted and reported.
- Copies are checked by size only. Open each recovered file to confirm it is fine.
- Redow does not connect to the internet and does not upload anything.
- Status of this version: the logic was tested with a fake phone (mock adb replies) and fake
  image files. It has NOT been run on a real phone, and the window has not been opened on
  Windows yet. If a step fails, the window or command shows a plain message saying what to fix.

FILES
- redow.py       the program (window and command mode)
- run_redow.bat  double-click launcher (tries the Pillow install once)
- README.txt     this file
