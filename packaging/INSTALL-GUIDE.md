# LegendPlex Analyzer for the laboratory

Use the copy supplied by the Stanic Lab. These builds have no verified publisher. If the source is uncertain, a warning mentions damage or malware, or your institution blocks the app, stop and contact IT. Keep your security settings on. You need no Python, terminal or internet connection to analyse a plate.

## Windows 11 on a 64-bit Intel or AMD PC

Download the file ending in **Windows-x64-Setup.exe**. Double-click it and confirm installation for your account. Choose **LegendPlex Analyzer** from Start.

For a portable copy, download **Windows-x64.zip** instead. Right-click it, choose **Extract All**, and open the extracted folder. Double-click **LegendPlex Analyzer.exe**. Keep the whole folder together.

[Microsoft Defender SmartScreen](https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation) may say “Windows protected your PC” and call the app unrecognised. Only if you have verified the copy with the lab, select **More info**, check the file name, then choose **Run anyway**.

## Mac with macOS 12.3 or later

Choose **Apple menu → About This Mac**. If Chip says Apple M1, M2 or another Apple chip, download **macOS-Apple-Silicon.zip**. If Processor says Intel, choose **macOS-Intel.zip**. Double-click the ZIP, move **LegendPlex Analyzer.app** into Applications and double-click the app.

[Gatekeeper](https://support.apple.com/en-us/102445) may say Apple cannot check the app for malicious software or verify its developer. Choose **Done** or **Cancel**. For a verified lab copy, within an hour open **Apple menu → System Settings → Privacy & Security**. On Monterey, open **System Preferences → Security & Privacy → General**. Find LegendPlex Analyzer, click **Open Anyway**, confirm with your Mac password or Touch ID if asked, then click **Open** or **Open Anyway** again.

## Working with plates

The [Quick Start](docs/QUICK-START.md) takes you through the demonstration plate. The [documentation index](docs/README.md) links to all seven guides. Open these links from the installation guide in the application folder on Windows or in `Contents/Resources` inside the Mac application. On a Mac, choose **Show Package Contents** in Finder to reach that folder.

Keep the small window open. When it says **Running**, your browser opens. Try **Open the demonstration plate**. To reopen the page, choose **Open in browser**. Each address works once. Choose **Quit** or close the small window when finished. Wait for saving to finish. The optional Assistant starts off on a new account.

Sessions and dropped files normally live in **LegendPlexAnalyzer → sessions** in your home folder. Keep the original raw files. Settings and any Assistant keys are in `%APPDATA%\legendplex-analyzer` on Windows or `~/.config/legendplex-analyzer` on Mac. Back up these folders privately.

Quit before updating. Install the new version or replace the whole extracted folder or Mac app. To remove an installed Windows version, open `%LOCALAPPDATA%\Programs`, delete its **LPA-** version folder and remove its Start shortcut if no version remains. For portable copies or Macs, delete the folder or app. Your data and settings stay in place.

The [licence](LICENSE.md) permits noncommercial use, changes and sharing with its terms and required notice. Educational institutions and public research organisations qualify. Commercial use needs separate permission. Use the app for research only.
