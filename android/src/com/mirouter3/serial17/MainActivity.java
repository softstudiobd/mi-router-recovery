package com.mirouter3.serial17;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Color;
import android.hardware.usb.UsbConstants;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbEndpoint;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.MediaStore;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * MI Router Universal v19 - all Xiaomi Mi Router models (profile-based), crash-proof by design.
 *
 * Rules:
 *  - onCreate ONLY builds the UI, inside catch(Throwable). No USB, no
 *    receiver, no file IO there. USB work starts on user tap (or a delayed
 *    scan after the UI is up), every entry point wrapped in catch(Throwable)
 *    that logs to screen instead of crashing.
 *  - A global uncaught-exception handler saves the stack trace; the next
 *    launch shows it in the log so the user can send a Problem Report.
 *  - Menu 1/2/3/4: tap = ARM. The digit is sent over TTL serial 25x/sec
 *    until the router detects it, then Y/N and Input prompts are answered
 *    automatically. Menu 9 is never sent.
 */
public class MainActivity extends Activity {

    private static final String ACTION_USB_PERMISSION =
            "com.mirouter3.serial17.USB_PERMISSION";
    private volatile int baud = 115200;
    private static final long DIGIT_INTERVAL_MS = 40;   // 25 per second
    private static final long Y_INTERVAL_MS = 100;

    private static final String[] BOOT_FLAG_COMMANDS = {
            "setenv flag_try_sys1_failed 1",
            "setenv flag_try_sys2_failed 0",
            "setenv flag_last_success 1",
            "saveenv",
            "reset",
    };

    // ------------------------------------------------------------ profiles
    // Menu styles: 0=unknown/terminal+RAM only, 1=Ralink U-Boot 1/2/3/4 menu,
    // 2=no numbered menu (Qualcomm/Filogic/other: terminal + manual commands).
    private static final class Profile {
        final String id, name, soc, routerIp, serverIp, defFile, note;
        final int baud, menuStyle;
        final long flashMax; // max bytes allowed for Menu-2-style flash write; 0=blocked
        final String[] detect;
        Profile(String id,String name,String soc,int baud,String rip,String sip,
                int menu,long fmax,String defFile,String note,String... detect){
            this.id=id;this.name=name;this.soc=soc;this.baud=baud;this.routerIp=rip;
            this.serverIp=sip;this.menuStyle=menu;this.flashMax=fmax;
            this.defFile=defFile;this.note=note;this.detect=detect;
        }
    }
    private static final Profile[] PROFILES = {
        new Profile("AUTO","Auto / Unknown","?",115200,"192.168.31.1","192.168.31.100",0,0,"mi.trx",
            "Unknown model: terminal + Menu 1 RAM catch only. Flash blocked until model is selected/detected."),
        new Profile("R1D","Mi Router R1D","BCM4709",115200,"192.168.31.1","192.168.31.100",2,0,"miwifi.bin",
            "No Ralink numbered menu. Terminal/manual only; use vendor USB recovery.","r1d","bcm4709"),
        new Profile("R2D","Mi Router R2D","IPQ8064",115200,"192.168.31.1","192.168.31.100",2,0,"miwifi.bin",
            "No Ralink numbered menu. Terminal/manual only; use vendor USB recovery.","r2d","ipq8064"),
        new Profile("R3","Mi Router 3 (R3)","MT7620",115200,"192.168.31.1","192.168.31.100",1,4194304L,"mi.trx",
            "Hardware-proven. Menu 2 writes BOTH kernel slots 4MB apart: file must be <=4MB or it overlaps/corrupts.",
            "model=r3 ","mt7620","mips openwrt linux-2.6.36"),
        new Profile("R3L","Mi Router 3L (R3L)","MT7628",115200,"192.168.31.1","192.168.31.10",1,8388608L,"test.bin",
            "Ralink menu profile. Verify partition size in log before any flash.","model=r3l","r3l"),
        new Profile("R3C","Mi Router 3C (R3C)","MT7628",115200,"192.168.31.1","192.168.31.10",1,8388608L,"test.bin",
            "Ralink menu profile (same family as R3L). Verify partitions before flash.","model=r3c","mi-router-3c","mir3c"),
        new Profile("R3G","Mi Router 3G (R3G)","MT7621",115200,"192.168.31.1","192.168.31.100",1,4194304L,"kernel1.bin",
            "Menu 2 writes both kernel slots; keep file <=4MB. Prefer SSH kernel1+rootfs0 route.",
            "mir3g","mi-router-3g","r3g"),
        new Profile("R3P","Mi Router 3 Pro (R3P)","MT7621",115200,"192.168.31.1","192.168.31.100",1,4194304L,"kernel1.bin",
            "Menu 2 writes both kernel slots; keep file <=4MB. Prefer SSH route.","mir3p","r3p","xiaomi_r3p"),
        new Profile("R3A","Mi Router 3A (R3A)","MT7628",115200,"192.168.31.1","192.168.31.100",1,8388608L,"test.bin",
            "Ralink menu profile. Verify partitions before flash.","model=r3a","mir3a","r3a"),
        new Profile("R4","Mi Router 4 (R4)","MT7621",115200,"192.168.31.1","192.168.31.100",1,4194304L,"kernel1.bin",
            "Ralink menu 1/2/3/4 (7/9 = bootloader, never sent). File <=4MB for Menu 2.","mir4","mi-router-4 ","model=r4 "),
        new Profile("R4A","Mi Router 4A (R4A)","MT7621/MT7628",115200,"192.168.31.1","192.168.31.100",1,4194304L,"test.bin",
            "Gigabit=MT7621, 100M=MT7628 (some 57600 baud - use Baud button if garbled). Stock bootdelay may be 0.",
            "mir4a","4a-gigabit","model=r4a"),
        new Profile("R4C","Mi Router 4C (R4C)","MT7628",115200,"192.168.31.1","192.168.31.100",1,8388608L,"test.bin",
            "Ralink menu profile. Verify partitions before flash.","mir4c","model=r4c"),
        new Profile("R4S","Mi Router 4S / AC1200 (R4S)","MT7621",115200,"192.168.31.1","192.168.31.100",1,4194304L,"test.bin",
            "Ralink menu profile. Verify partitions before flash.","mir4s","model=r4s","ac1200"),
        new Profile("AX1800","Redmi AX1800 / AX5","IPQ6000",115200,"192.168.31.1","192.168.31.100",2,0,"miwifi.bin",
            "Qualcomm: no numbered menu. Terminal/manual; vendor TFTP recovery (reset hold).","ax1800","ipq6000","r1800"),
        new Profile("AX3600","Mi AX3600","IPQ8071",115200,"192.168.31.1","192.168.31.100",2,0,"miwifi.bin",
            "Qualcomm: no numbered menu. UART needs uart_en=1+boot_wait=on. Vendor TFTP recovery.",
            "ax3600","ipq807x","r3600"),
        new Profile("AX6000","Redmi/Xiaomi AX6000","MT7986/IPQ5018",115200,"192.168.31.1","192.168.31.100",2,0,"miwifi.bin",
            "Filogic/Qualcomm: no numbered menu. Terminal/manual; vendor TFTP recovery.","ax6000","mt7986","ipq5018"),
        new Profile("GENERIC","Generic Xiaomi (other)","?",115200,"192.168.31.1","192.168.31.100",0,0,"test.bin",
            "Other model: terminal + Menu 1 RAM catch only. Flash blocked."),
    };
    private volatile Profile profile = PROFILES[0];
    private volatile boolean profileManual = false;
    private Button modelButton;
    private Button baudButton;
    private Button autoFixButton;
    private final java.util.List<Button> chipButtons = new java.util.ArrayList<Button>();
    private final java.util.List<String> chipCmds = new java.util.ArrayList<String>();

    // ------------------------------------------------------------ UI refs
    private TextView statusView;
    private TextView diagView;
    private TextView logView;
    private ScrollView logScroll;
    private EditText filenameEdit;
    private EditText manualEdit;
    private final Button[] menuButtons = new Button[5];
    private Button stopButton;
    private final Handler ui = new Handler(Looper.getMainLooper());

    // ------------------------------------------------------------ state
    private volatile boolean armed = false;
    private volatile int mode = 2;
    private volatile String engineState = "IDLE";
    private volatile int inputCount = 0;
    private volatile long digitSent = 0;
    private volatile long ySent = 0;
    private volatile long rxBytes = 0;
    private volatile long lastRxAt = 0;
    private volatile long armedAt = 0;
    private volatile boolean promptSeen = false;
    private String watchdogPrevState = "";
    private long watchdogStateSince = 0;
    private boolean staleDiagShown = false;
    private volatile boolean badCrcNoted = false;
    private volatile boolean successNoted = false;
    private String rxBuf = "";          // guarded by engineLock
    private String rxTail = "";         // guarded by rxLock
    private long lastInputAnswerAt = 0; // guarded by engineLock
    private final Object engineLock = new Object();
    private final Object rxLock = new Object();
    private final Object writeLock = new Object();

    // ------------------------------------------------------------ USB
    private UsbManager usbManager;
    private UsbDevice device;
    private UsbDeviceConnection conn;
    private UsbInterface usbInterface;
    private UsbEndpoint epIn;
    private UsbEndpoint epOut;
    private volatile boolean connected = false;
    private volatile String adapterName = "none";
    private volatile String adapterIds = "";
    private volatile boolean receiverRegistered = false;
    private volatile boolean permissionPending = false;
    private Thread readerThread;
    private Thread floodThread;
    private PowerManager.WakeLock wakeLock;

    // ============================================================ lifecycle
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            installCrashHandler();
            buildUi();
            log("[app] MI Router Universal v19 ready. All Mi Router models, profile-based. Baud " + baud + " 8N1.");
            log("[app] Model: Auto/Unknown - tap Model to select, or power router ON and it auto-detects from boot log. Only R3 is hardware-proven.");
            log("[app] Tap Connect, or tap a Menu button - adapter is "
                    + "auto-detected. Menu digit is sent 25x/sec over TTL "
                    + "until the router detects it.");
            // Delayed, guarded: previous crash report + first USB scan.
            ui.postDelayed(new Runnable() {
                @Override public void run() {
                    safe("startup-checks", new Runnable() {
                        @Override public void run() {
                            showPreviousCrashIfAny();
                            scanUsb(false);
                        }
                    });
                }
            }, 800);
            startWatchdog();
        } catch (Throwable t) {
            showFatalOnScreen(t);
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        safe("onStart", new Runnable() {
            @Override public void run() { registerUsbReceiver(); }
        });
    }

    @Override
    protected void onStop() {
        safe("onStop", new Runnable() {
            @Override public void run() { unregisterUsbReceiver(); }
        });
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        safe("onDestroy", new Runnable() {
            @Override public void run() {
                armed = false;
                closeConnection("app closing");
                releaseWakeLock();
            }
        });
        super.onDestroy();
    }

    private void installCrashHandler() {
        try {
            final Thread.UncaughtExceptionHandler previous =
                    Thread.getDefaultUncaughtExceptionHandler();
            Thread.setDefaultUncaughtExceptionHandler(
                    new Thread.UncaughtExceptionHandler() {
                        @Override
                        public void uncaughtException(Thread thread, Throwable ex) {
                            try {
                                StringWriter sw = new StringWriter();
                                ex.printStackTrace(new PrintWriter(sw));
                                File dir = getExternalFilesDir(null);
                                if (dir == null) dir = getFilesDir();
                                File f = new File(dir, "last_crash.txt");
                                FileOutputStream out = new FileOutputStream(f);
                                out.write(("Thread: " + thread.getName() + "\n"
                                        + sw.toString())
                                        .getBytes(StandardCharsets.UTF_8));
                                out.close();
                            } catch (Throwable ignored) {
                            }
                            if (previous != null) {
                                previous.uncaughtException(thread, ex);
                            }
                        }
                    });
        } catch (Throwable ignored) {
        }
    }

    private void showPreviousCrashIfAny() {
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) dir = getFilesDir();
            File f = new File(dir, "last_crash.txt");
            if (!f.exists() || f.length() == 0) return;
            byte[] data = new byte[(int) Math.min(f.length(), 20000)];
            FileInputStream in = new FileInputStream(f);
            int n = in.read(data);
            in.close();
            log("[crash] Previous crash report found - copy Problem Report "
                    + "and send it:\n"
                    + new String(data, 0, Math.max(n, 0), StandardCharsets.UTF_8));
            // Keep the file until the user clears the log; rename so it is
            // not shown again every launch.
            File old = new File(dir, "last_crash_shown.txt");
            if (old.exists()) old.delete();
            f.renameTo(old);
        } catch (Throwable t) {
            log("[crash] Could not read previous crash report: " + t);
        }
    }

    private void showFatalOnScreen(Throwable t) {
        try {
            TextView tv = new TextView(this);
            StringWriter sw = new StringWriter();
            t.printStackTrace(new PrintWriter(sw));
            tv.setText("MI Router Universal v19 could not start its UI.\n"
                    + "Please screenshot this and send it:\n\n" + sw.toString());
            tv.setTextColor(Color.RED);
            tv.setPadding(32, 32, 32, 32);
            ScrollView sv = new ScrollView(this);
            sv.addView(tv);
            setContentView(sv);
        } catch (Throwable ignored) {
        }
    }

    private interface SafeRunnable { void run() throws Throwable; }

    private void safe(final String where, final SafeRunnable r) {
        try {
            r.run();
        } catch (Throwable t) {
            log("[error] " + where + ": " + t);
            setDiag("Error in " + where + ": " + t.getMessage()
                    + " - app is still running, copy Problem Report.");
        }
    }

    private void safe(String where, final Runnable r) {
        safe(where, new SafeRunnable() {
            @Override public void run() { r.run(); }
        });
    }

    // ============================================================ UI build
    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private LinearLayout column(Context ctx) {
        LinearLayout l = new LinearLayout(ctx);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(dp(8), dp(6), dp(8), dp(6));
        return l;
    }

    private TextView label(String text, float size, boolean bold, int color) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(size);
        if (bold) tv.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        tv.setTextColor(color);
        tv.setPadding(0, dp(1), 0, dp(1));
        tv.setIncludeFontPadding(false);
        return tv;
    }

    private Button button(String text, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(13);
        b.setAllCaps(false);
        b.setSingleLine(false);
        b.setMaxLines(2);
        b.setIncludeFontPadding(false);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setPadding(dp(2), dp(2), dp(2), dp(2));
        b.setOnClickListener(listener);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(36));
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        b.setLayoutParams(lp);
        return b;
    }

    private LinearLayout row() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.HORIZONTAL);
        return l;
    }

    private void addWeighted(LinearLayout row, View v, float weight) {
        addWeightedH(row, v, weight, 36);
    }

    private void addWeightedH(LinearLayout row, View v, float weight, int heightDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                0, dp(heightDp), weight);
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        v.setLayoutParams(lp);
        row.addView(v);
    }

    private void buildUi() {
        // Compact one-screen layout (portrait, no main scroll, nothing cut):
        // title/status/diag, Connect, Menu 1-4, STOP+file, TERMINAL (weight=1,
        // always visible), command input+Send, click-only command chips,
        // bottom Copy/Save/Share/Report/Clear. All widths are weights (0dp),
        // all heights fixed dp, so 360dp width / large font cannot overflow.
        LinearLayout main = column(this);
        main.setBackgroundColor(Color.WHITE);

        TextView title = label("MI Router Universal v19", 16, true,
                Color.rgb(27, 94, 32));
        title.setMaxLines(1);
        main.addView(title);
        statusView = label("Adapter: waiting", 13, true, Color.BLACK);
        statusView.setMaxLines(3);
        main.addView(statusView);
        diagView = label("Plug in TTL adapter, tap a Menu button.", 12, false,
                Color.rgb(230, 81, 0));
        diagView.setMaxLines(2);
        main.addView(diagView);

        LinearLayout rModel = row();
        modelButton = button("Model: Auto", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("model-button", new Runnable() {
                    @Override public void run() { showModelDialog(); }
                });
            }
        });
        modelButton.setTextSize(13);
        modelButton.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        addWeighted(rModel, modelButton, 2);
        baudButton = button("115200", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("baud-button", new Runnable() {
                    @Override public void run() { cycleBaud(); }
                });
            }
        });
        baudButton.setTextSize(13);
        addWeighted(rModel, baudButton, 1);
        main.addView(rModel);

        LinearLayout r1 = row();
        addWeighted(r1, button("Connect", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("connect-button", new Runnable() {
                    @Override public void run() { scanUsb(true); }
                });
            }
        }), 1);
        addWeighted(r1, button("Disconnect", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("disconnect-button", new Runnable() {
                    @Override public void run() {
                        disarm("disconnected by user");
                        closeConnection("user tapped Disconnect");
                    }
                });
            }
        }), 1);
        main.addView(r1);

        String[] menuLabels = {"", "1 RAM", "2 FLASH", "3 Boot", "4 Cmd"};
        LinearLayout r2 = row();
        for (int m = 1; m <= 4; m++) {
            final int mm = m;
            Button b = button(menuLabels[m], new View.OnClickListener() {
                @Override public void onClick(View v) {
                    safe("menu-button", new Runnable() {
                        @Override public void run() { armMenu(mm); }
                    });
                }
            });
            b.setTextSize(14);
            b.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
            menuButtons[m] = b;
            addWeightedH(r2, b, 1, 44);
        }
        main.addView(r2);

        // STOP + filename on one compact row.
        LinearLayout rf = row();
        stopButton = button("STOP", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("stop-button", new Runnable() {
                    @Override public void run() { disarm("STOP tapped"); }
                });
            }
        });
        stopButton.setTextSize(14);
        stopButton.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        stopButton.setEnabled(false);
        addWeighted(rf, stopButton, 1);
        TextView fl = label("File:", 13, true, Color.BLACK);
        fl.setGravity(Gravity.CENTER_VERTICAL);
        addWeighted(rf, fl, 0.6f);
        filenameEdit = new EditText(this);
        filenameEdit.setText("mi.trx");
        filenameEdit.setTextSize(13);
        filenameEdit.setSingleLine(true);
        filenameEdit.setIncludeFontPadding(false);
        filenameEdit.setPadding(dp(6), dp(2), dp(6), dp(2));
        filenameEdit.setInputType(InputType.TYPE_CLASS_TEXT);
        addWeighted(rf, filenameEdit, 2.4f);
        main.addView(rf);

        // TERMINAL: centerpiece, fills all remaining space, always visible.
        logView = new TextView(this);
        logView.setTextSize(12);
        logView.setTypeface(android.graphics.Typeface.MONOSPACE);
        logView.setTextColor(Color.rgb(0, 230, 0));
        logView.setGravity(Gravity.TOP | Gravity.START);
        logView.setPadding(dp(6), dp(4), dp(6), dp(4));
        logScroll = new ScrollView(this);
        logScroll.setBackgroundColor(Color.rgb(18, 18, 18));
        logScroll.setFillViewport(true);
        logScroll.addView(logView, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        lp.setMargins(dp(2), dp(4), dp(2), dp(4));
        logScroll.setLayoutParams(lp);
        main.addView(logScroll);

        // Command input + Send, directly under terminal, always visible.
        LinearLayout rIn = row();
        manualEdit = new EditText(this);
        manualEdit.setHint("Type command");
        manualEdit.setTextSize(13);
        manualEdit.setSingleLine(true);
        manualEdit.setIncludeFontPadding(false);
        manualEdit.setPadding(dp(6), dp(2), dp(6), dp(2));
        manualEdit.setInputType(InputType.TYPE_CLASS_TEXT);
        addWeighted(rIn, manualEdit, 3);
        addWeighted(rIn, button("Send", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("send-button", new Runnable() {
                    @Override public void run() {
                        String cmd = manualEdit.getText().toString().trim();
                        if (!cmd.isEmpty()) {
                            sendCommand(cmd);
                            manualEdit.setText("");
                        }
                    }
                });
            }
        }), 1);
        main.addView(rIn);

        // Click-only commands: AUTO fix prominent, then 4-column chips.
        // Short labels fit 360dp; full command is the content description
        // and is logged when sent.
        Button autoBtn = button("AUTO boot-flag fix (R3 only)", new View.OnClickListener() {
            @Override public void onClick(View v) {
                safe("auto-fix-button", new Runnable() {
                    @Override public void run() { startAutoBootFlagFix(); }
                });
            }
        });
        autoBtn.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        autoFixButton = autoBtn;
        main.addView(autoBtn);
        String[][] cmds = {
                {"sys1=1", "setenv flag_try_sys1_failed 1"},
                {"sys2=0", "setenv flag_try_sys2_failed 0"},
                {"last=1", "setenv flag_last_success 1"},
                {"saveenv", "saveenv"},
                {"reset", "reset"},
                {"printenv", "printenv"},
                {"cat /proc/mtd", "cat /proc/mtd"},
                {"ifconfig", "ifconfig"},
                {"reboot", "reboot"},
                {"help", "help"},
        };
        for (int i = 0; i < cmds.length; i += 4) {
            LinearLayout r = row();
            for (int j = i; j < Math.min(i + 4, cmds.length); j++) {
                final String cmd = cmds[j][1];
                Button b = button(cmds[j][0], new View.OnClickListener() {
                    @Override public void onClick(View v) {
                        safe("command-button", new Runnable() {
                            @Override public void run() {
                                if (cmd.startsWith("cat") || cmd.equals("ifconfig")
                                        || cmd.equals("reboot")) {
                                    log("[warn] '" + cmd + "' is a Linux command - "
                                            + "only after Linux has booted.");
                                }
                                sendCommand(cmd);
                            }
                        });
                    }
                });
                b.setTextSize(12);
                b.setContentDescription(cmd);
                chipButtons.add(b);
                chipCmds.add(cmd);
                addWeighted(r, b, 1);
            }
            // Pad a short last row so chip widths stay equal.
            for (int j = cmds.length; j < i + 4; j++) {
                View spacer = new View(this);
                addWeighted(r, spacer, 1);
            }
            main.addView(r);
        }

        LinearLayout r5 = row();
        String[] bottomLabels = {"Copy", "Save", "Share", "Report", "Clear"};
        for (int i = 0; i < bottomLabels.length; i++) {
            final int idx = i;
            Button b = button(bottomLabels[i], new View.OnClickListener() {
                @Override public void onClick(View v) {
                    safe("bottom-button", new Runnable() {
                        @Override public void run() {
                            if (idx == 0) {
                                copyToClipboard("MI Router log", logText());
                            } else if (idx == 1) {
                                saveLog();
                            } else if (idx == 2) {
                                shareLog();
                            } else if (idx == 3) {
                                copyToClipboard("MI Router problem report",
                                        problemReport());
                            } else if (logView != null) {
                                logView.setText("");
                            }
                        }
                    });
                }
            });
            b.setTextSize(12);
            addWeighted(r5, b, 1);
        }
        main.addView(r5);

        setContentView(main);
        updateMenuButtons();
    }

    private void updateMenuButtons() {
        ui.post(new Runnable() {
            @Override public void run() {
                try {
                    String[] labels = {"", "1 RAM", "2 FLASH", "3 Boot", "4 Cmd"};
                    for (int m = 1; m <= 4; m++) {
                        if (menuButtons[m] == null) continue;
                        boolean active = armed && mode == m;
                        boolean enabled = menuAllowed(m);
                        menuButtons[m].setEnabled(enabled || active);
                        menuButtons[m].setText(enabled ? labels[m] : labels[m] + " x");
                        menuButtons[m].setBackgroundColor(active
                                ? Color.rgb(46, 125, 50) : Color.rgb(224, 224, 224));
                        menuButtons[m].setTextColor(active ? Color.WHITE
                                : (enabled ? Color.BLACK : Color.rgb(158, 158, 158)));
                    }
                    if (modelButton != null) {
                        modelButton.setText("Model: " + profile.id
                                + (profileManual ? "" : " (auto)"));
                    }
                    if (baudButton != null) baudButton.setText(String.valueOf(baud));
                    if (autoFixButton != null) {
                        boolean r3 = "R3".equals(profile.id);
                        autoFixButton.setEnabled(r3);
                        autoFixButton.setText(r3 ? "AUTO boot-flag fix (R3)"
                                : "AUTO boot-flag fix (R3 only)");
                    }
                    for (int i = 0; i < chipButtons.size(); i++) {
                        String c = chipCmds.get(i);
                        boolean ralinkChip = c.startsWith("setenv flag_")
                                || c.equals("saveenv");
                        chipButtons.get(i).setEnabled(!ralinkChip
                                || profile.menuStyle == 1);
                    }
                    if (stopButton != null) stopButton.setEnabled(armed);
                } catch (Throwable ignored) {
                }
            }
        });
    }

    // ============================================================ log/status
    private String nowTime() {
        return new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
    }

    private void log(final String msg) {
        ui.post(new Runnable() {
            @Override public void run() {
                try {
                    if (logView == null) return;
                    String cur = logView.getText().toString();
                    if (cur.length() > 120000) {
                        cur = cur.substring(cur.length() - 80000);
                    }
                    logView.setText(cur + "[" + nowTime() + "] " + msg + "\n");
                    if (logScroll != null) {
                        logScroll.post(new Runnable() {
                            @Override public void run() {
                                try { logScroll.fullScroll(View.FOCUS_DOWN); }
                                catch (Throwable ignored) { }
                            }
                        });
                    }
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private void logSerial(final String text) {
        // Partial lines shown live, exactly as received.
        ui.post(new Runnable() {
            @Override public void run() {
                try {
                    if (logView == null) return;
                    String cur = logView.getText().toString();
                    if (cur.length() > 120000) {
                        cur = cur.substring(cur.length() - 80000);
                    }
                    logView.setText(cur + text);
                    if (logScroll != null) {
                        logScroll.post(new Runnable() {
                            @Override public void run() {
                                try { logScroll.fullScroll(View.FOCUS_DOWN); }
                                catch (Throwable ignored) { }
                            }
                        });
                    }
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private void setDiag(final String msg) {
        ui.post(new Runnable() {
            @Override public void run() {
                try { if (diagView != null) diagView.setText(msg); }
                catch (Throwable ignored) { }
            }
        });
    }

    private String statusText() {
        long ago = lastRxAt == 0 ? -1 : (System.currentTimeMillis() - lastRxAt) / 1000;
        long elapsed = armedAt == 0 ? 0 : (System.currentTimeMillis() - armedAt) / 1000;
        return profile.id + " " + baud + " | " + adapterName
                + (adapterIds.isEmpty() ? "" : " " + adapterIds)
                + (connected ? " CONNECTED" : " waiting")
                + " | " + (armed ? ("Menu " + mode + " ARMED") : "not armed")
                + " " + engineState
                + " | RX " + rxBytes
                + (ago < 0 ? " (none)" : " (" + ago + "s ago)")
                + " | Sent " + digitSent
                + (armed ? " @25/s " + elapsed + "s" : "");
    }

    private void startWatchdog() {
        final Runnable tick = new Runnable() {
            @Override public void run() {
                safe("watchdog", new Runnable() {
                    @Override public void run() {
                        if (statusView != null) statusView.setText(statusText());
                        long now = System.currentTimeMillis();
                        if (!engineState.equals(watchdogPrevState)) {
                            watchdogPrevState = engineState;
                            watchdogStateSince = now;
                        }
                        long rxAgoMs = lastRxAt == 0 ? -1 : now - lastRxAt;
                        if (armed && rxAgoMs > 5000) {
                            staleDiagShown = true;
                            setDiag("Waiting - no data for " + (rxAgoMs / 1000)
                                    + "s. Power cycle the router (OFF, then ON).");
                        } else if (staleDiagShown && armed && rxAgoMs >= 0
                                && rxAgoMs <= 5000) {
                            staleDiagShown = false;
                            setDiag("Receiving data - State: " + engineState + ".");
                        }
                        // Stall fix: stuck in CONFIRM/INPUTS with no RX for
                        // ~10s (screenshot: INPUTS, RX last 48s ago) -> log
                        // diagnosis and re-arm to CATCHING, unlimited until
                        // STOP or success.
                        if (armed && connected
                                && ("CONFIRM".equals(engineState)
                                    || "INPUTS".equals(engineState))
                                && lastRxAt > 0 && rxAgoMs > 10000
                                && now - watchdogStateSince > 10000) {
                            synchronized (engineLock) {
                                if (armed && ("CONFIRM".equals(engineState)
                                        || "INPUTS".equals(engineState))) {
                                    log("[auto] No data for " + (rxAgoMs / 1000)
                                            + "s in " + engineState
                                            + " - router may have missed the prompt "
                                            + "or powered off. Re-arming Menu " + mode
                                            + " catch (digit 25x/sec). Power cycle "
                                            + "the router.");
                                    engineState = "CATCHING";
                                    inputCount = 0;
                                    rxBuf = "";
                                }
                            }
                            watchdogPrevState = engineState;
                            watchdogStateSince = now;
                            setDiag("Re-armed Menu " + mode
                                    + " - power cycle the router (OFF, then ON).");
                        }
                        // Armed but no adapter: keep scanning (module problems
                        // must not kill the catch).
                        if (armed && !connected && !permissionPending) {
                            scanUsb(false);
                        }
                    }
                });
                ui.postDelayed(this, 1000);
            }
        };
        ui.postDelayed(tick, 1000);
    }

    private String logText() {
        try {
            return logView == null ? "" : logView.getText().toString();
        } catch (Throwable t) {
            return "";
        }
    }

    private String problemReport() {
        String log = logText();
        if (log.length() > 30000) log = log.substring(log.length() - 30000);
        return "MI Router Universal v19 Problem Report\n"
                + "Phone: " + Build.MANUFACTURER + " " + Build.MODEL
                + " Android " + Build.VERSION.RELEASE
                + " (SDK " + Build.VERSION.SDK_INT + ")\n"
                + "Status: " + statusText() + "\n"
                + "Diagnosis: " + (diagView == null ? "" : diagView.getText()) + "\n"
                + "---- log tail ----\n" + log;
    }

    private void copyToClipboard(String label, String text) {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm == null) {
            log("[error] Clipboard not available.");
            return;
        }
        cm.setPrimaryClip(ClipData.newPlainText(label, text));
        Toast.makeText(this, "Copied - now paste it in chat", Toast.LENGTH_SHORT).show();
        log("[app] Copied to clipboard (" + text.length() + " chars).");
    }

    private void saveLog() {
      try {
        String name = "mi-router-log-"
                + new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(new Date())
                + ".txt";
        String text = problemReport();
        if (Build.VERSION.SDK_INT >= 29) {
            ContentValues cv = new ContentValues();
            cv.put(MediaStore.Downloads.DISPLAY_NAME, name);
            cv.put(MediaStore.Downloads.MIME_TYPE, "text/plain");
            cv.put(MediaStore.Downloads.RELATIVE_PATH, "Download/MiRouter3");
            Uri uri = getContentResolver().insert(
                    MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
            if (uri == null) throw new IllegalStateException("MediaStore insert failed");
            OutputStream out = getContentResolver().openOutputStream(uri);
            if (out == null) throw new IllegalStateException("Cannot open Downloads file");
            try {
                out.write(text.getBytes(StandardCharsets.UTF_8));
            } finally {
                out.close();
            }
            log("[app] Log saved to Downloads/MiRouter3/" + name);
            Toast.makeText(this, "Saved to Downloads/MiRouter3", Toast.LENGTH_SHORT).show();
        } else {
            File dir = getExternalFilesDir(null);
            if (dir == null) dir = getFilesDir();
            File f = new File(dir, name);
            FileOutputStream out = new FileOutputStream(f);
            try {
                out.write(text.getBytes(StandardCharsets.UTF_8));
            } finally {
                out.close();
            }
            log("[app] Log saved: " + f.getAbsolutePath());
        }
      } catch (Throwable t) {
        log("[error] Save log failed: " + t);
      }
    }

    private void shareLog() {
        String text = problemReport();
        if (text.length() > 100000) text = text.substring(text.length() - 100000);
        Intent intent = new Intent(Intent.ACTION_SEND);
        intent.setType("text/plain");
        intent.putExtra(Intent.EXTRA_SUBJECT, "MI Router Universal v19 log");
        intent.putExtra(Intent.EXTRA_TEXT, text);
        startActivity(Intent.createChooser(intent, "Share log"));
    }

    // ============================================================ USB
    private static String chipName(int vid, int pid) {
        if (vid == 0x067B) return "PL2303";
        if (vid == 0x10C4) return "CP2102";
        if (vid == 0x1A86 && pid == 0x5523) return "CH341";
        if (vid == 0x1A86) return "CH340";
        if (vid == 0x0403) return "FTDI";
        return "USB-Serial";
    }

    private static boolean isKnownTtl(int vid) {
        return vid == 0x067B || vid == 0x10C4 || vid == 0x1A86 || vid == 0x0403;
    }

    private final BroadcastReceiver usbReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            safe("usb-receiver", new Runnable() {
                @Override public void run() {
                    String action = intent.getAction();
                    if (ACTION_USB_PERMISSION.equals(action)) {
                        permissionPending = false;
                        UsbDevice dev = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                        boolean granted = intent.getBooleanExtra(
                                UsbManager.EXTRA_PERMISSION_GRANTED, false);
                        log("[usb] Permission " + (granted ? "GRANTED" : "DENIED")
                                + (dev == null ? "" : " for " + chipName(
                                        dev.getVendorId(), dev.getProductId())));
                        if (granted && dev != null) {
                            connect(dev);
                        } else {
                            setDiag("USB permission denied. Tap Connect and allow "
                                    + "the permission popup.");
                        }
                    } else if (UsbManager.ACTION_USB_DEVICE_ATTACHED.equals(action)) {
                        UsbDevice dev = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                        log("[usb] Adapter attached"
                                + (dev == null ? "" : ": " + chipName(
                                        dev.getVendorId(), dev.getProductId())
                                        + String.format(Locale.US, " %04X:%04X",
                                                dev.getVendorId(), dev.getProductId())));
                        scanUsb(false);
                    } else if (UsbManager.ACTION_USB_DEVICE_DETACHED.equals(action)) {
                        UsbDevice dev = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                        log("[usb] Adapter detached"
                                + (dev == null ? "" : ": " + chipName(
                                        dev.getVendorId(), dev.getProductId())));
                        if (device != null && dev != null
                                && device.getDeviceId() == dev.getDeviceId()) {
                            closeConnection("adapter detached");
                            if (armed) {
                                engineState = "WAITING-ADAPTER";
                                setDiag("Adapter unplugged - still ARMED Menu " + mode
                                        + ", waiting for adapter. Plug it back in.");
                            }
                        }
                    }
                }
            });
        }
    };

    private void registerUsbReceiver() {
        if (receiverRegistered) return;
        IntentFilter filter = new IntentFilter();
        filter.addAction(ACTION_USB_PERMISSION);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(usbReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(usbReceiver, filter);
        }
        receiverRegistered = true;
    }

    private void unregisterUsbReceiver() {
        if (!receiverRegistered) return;
        try { unregisterReceiver(usbReceiver); } catch (Throwable ignored) { }
        receiverRegistered = false;
    }

    private UsbManager usb() {
        if (usbManager == null) {
            usbManager = (UsbManager) getSystemService(Context.USB_SERVICE);
        }
        return usbManager;
    }

    private void scanUsb(boolean userTapped) {
        safe("scan-usb", new Runnable() {
            @Override public void run() {
                UsbManager mgr = usb();
                if (mgr == null) {
                    log("[usb] UsbManager not available on this phone.");
                    setDiag("USB host not available on this phone.");
                    return;
                }
                registerUsbReceiver();
                HashMap<String, UsbDevice> map = mgr.getDeviceList();
                List<UsbDevice> candidates = new ArrayList<UsbDevice>();
                List<UsbDevice> others = new ArrayList<UsbDevice>();
                for (UsbDevice dev : map.values()) {
                    if (isKnownTtl(dev.getVendorId())) candidates.add(dev);
                    else others.add(dev);
                }
                // Prefer the user's PL2303 first.
                UsbDevice best = null;
                int[] preference = {0x067B, 0x10C4, 0x1A86, 0x0403};
                for (int vid : preference) {
                    for (UsbDevice dev : candidates) {
                        if (dev.getVendorId() == vid) { best = dev; break; }
                    }
                    if (best != null) break;
                }
                if (best == null && !candidates.isEmpty()) best = candidates.get(0);

                if (best == null) {
                    adapterName = "none";
                    adapterIds = "";
                    if (userTapped) {
                        StringBuilder sb = new StringBuilder(
                                "[usb] No TTL adapter found. USB devices seen: ");
                        if (map.isEmpty()) sb.append("none");
                        for (UsbDevice dev : map.values()) {
                            sb.append(String.format(Locale.US, "%04X:%04X ",
                                    dev.getVendorId(), dev.getProductId()));
                        }
                        log(sb.toString());
                        setDiag("No TTL adapter detected. Check OTG cable, "
                                + "adapter plugged in, then tap Connect / Scan.");
                    }
                    return;
                }

                adapterName = chipName(best.getVendorId(), best.getProductId());
                adapterIds = String.format(Locale.US, "(%04X:%04X)",
                        best.getVendorId(), best.getProductId());
                if (connected && device != null
                        && device.getDeviceId() == best.getDeviceId()) {
                    return; // already connected to it
                }
                if (mgr.hasPermission(best)) {
                    connect(best);
                } else if (!permissionPending) {
                    permissionPending = true;
                    log("[usb] Found " + adapterName + " " + adapterIds
                            + " - asking USB permission...");
                    setDiag("Allow the USB permission popup for " + adapterName + ".");
                    Intent intent = new Intent(ACTION_USB_PERMISSION);
                    intent.setPackage(getPackageName());
                    PendingIntent pi = PendingIntent.getBroadcast(
                            MainActivity.this, 0, intent,
                            PendingIntent.FLAG_UPDATE_CURRENT
                                    | PendingIntent.FLAG_MUTABLE);
                    mgr.requestPermission(best, pi);
                }
            }
        });
    }

    private void connect(final UsbDevice dev) {
        safe("connect", new Runnable() {
            @Override public void run() {
                closeConnection("reconnecting");
                UsbManager mgr = usb();
                if (mgr == null) return;
                UsbDeviceConnection c = mgr.openDevice(dev);
                if (c == null) {
                    log("[usb] openDevice failed for " + chipName(
                            dev.getVendorId(), dev.getProductId())
                            + " - permission or OTG problem.");
                    setDiag("Could not open adapter. Replug OTG, tap Connect.");
                    return;
                }
                UsbInterface foundIface = null;
                UsbEndpoint in = null, out = null;
                for (int i = 0; i < dev.getInterfaceCount(); i++) {
                    UsbInterface iface = dev.getInterface(i);
                    UsbEndpoint tin = null, tout = null;
                    for (int e = 0; e < iface.getEndpointCount(); e++) {
                        UsbEndpoint ep = iface.getEndpoint(e);
                        if (ep.getType() != UsbConstants.USB_ENDPOINT_XFER_BULK) continue;
                        if (ep.getDirection() == UsbConstants.USB_DIR_IN) tin = ep;
                        else tout = ep;
                    }
                    if (tin != null && tout != null) {
                        foundIface = iface;
                        in = tin;
                        out = tout;
                        // Prefer vendor-specific interface (PL2303/CP210x/CH340/FTDI)
                        if (iface.getInterfaceClass() == UsbConstants.USB_CLASS_VENDOR_SPEC) {
                            break;
                        }
                    }
                }
                if (foundIface == null) {
                    log("[usb] No bulk IN/OUT endpoints on this device - "
                            + "not a TTL serial adapter?");
                    try { c.close(); } catch (Throwable ignored) { }
                    return;
                }
                if (!c.claimInterface(foundIface, true)) {
                    log("[usb] claimInterface failed - another app may hold the adapter. "
                            + "Close Serial USB Terminal and try again.");
                    try { c.close(); } catch (Throwable ignored) { }
                    return;
                }
                device = dev;
                conn = c;
                usbInterface = foundIface;
                epIn = in;
                epOut = out;
                adapterName = chipName(dev.getVendorId(), dev.getProductId());
                adapterIds = String.format(Locale.US, "(%04X:%04X)",
                        dev.getVendorId(), dev.getProductId());
                initChip(dev.getVendorId(), dev.getProductId());
                connected = true;
                log("[usb] CONNECTED " + adapterName + " " + adapterIds
                        + " at " + baud + " 8N1.");
                setDiag(armed
                        ? "Adapter connected, Menu " + mode + " ARMED - now power "
                                + "the router OFF, then ON."
                        : "Adapter connected. Tap a Menu button, then power the "
                                + "router OFF, then ON.");
                startReader();
                if (armed && "WAITING-ADAPTER".equals(engineState)) {
                    engineState = "CATCHING";
                    log("[auto] Adapter back - resuming Menu " + mode + " catch.");
                }
            }
        });
    }

    private void closeConnection(String reason) {
        UsbDeviceConnection c = conn;
        conn = null;
        connected = false;
        device = null;
        epIn = null;
        epOut = null;
        if (c != null) {
            try {
                if (usbInterface != null) c.releaseInterface(usbInterface);
            } catch (Throwable ignored) { }
            try { c.close(); } catch (Throwable ignored) { }
            log("[usb] Connection closed (" + reason + ").");
        }
        usbInterface = null;
    }

    private int ctrl(int type, int req, int value, int index, byte[] data, int len) {
        UsbDeviceConnection c = conn;
        if (c == null) return -1;
        try {
            return c.controlTransfer(type, req, value, index, data, len, 1000);
        } catch (Throwable t) {
            log("[usb] controlTransfer error: " + t);
            return -1;
        }
    }

    private void initChip(int vid, int pid) {
        safe("init-chip", new Runnable() {
            @Override public void run() {
                if (vid == 0x067B) initPl2303();
                else if (vid == 0x10C4) initCp210x();
                else if (vid == 0x1A86) initCh340();
                else if (vid == 0x0403) initFtdi();
                else initCdc();
            }
        });
    }

    private void plVendorRead(int value) {
        ctrl(0xC0, 0x01, value, 0, new byte[1], 1);
    }

    private void plVendorWrite(int value, int index) {
        ctrl(0x40, 0x01, value, index, null, 0);
    }

    private byte[] lineCoding() {
        byte[] b = new byte[7];
        b[0] = (byte) (baud & 0xFF);
        b[1] = (byte) ((baud >> 8) & 0xFF);
        b[2] = (byte) ((baud >> 16) & 0xFF);
        b[3] = (byte) ((baud >> 24) & 0xFF);
        b[4] = 0; // 1 stop bit
        b[5] = 0; // no parity
        b[6] = 8; // 8 data bits
        return b;
    }

    private void initPl2303() {
        // Sequence proven in the original v12 app.
        plVendorRead(0x8484);
        plVendorWrite(0x0404, 0);
        plVendorRead(0x8484);
        plVendorRead(0x8383);
        plVendorRead(0x8484);
        plVendorWrite(0x0404, 1);
        plVendorRead(0x8484);
        plVendorRead(0x8383);
        plVendorWrite(0, 1);
        plVendorWrite(1, 0);
        plVendorWrite(2, 0x44);
        int r1 = ctrl(0x21, 0x20, 0, 0, lineCoding(), 7);   // SET_LINE_CODING
        int r2 = ctrl(0x21, 0x22, 3, 0, null, 0);          // DTR+RTS on
        log("[pl2303] init done, lineCoding=" + r1 + " controlLines=" + r2);
    }

    private void initCp210x() {
        int r0 = ctrl(0x41, 0x00, 1, 0, null, 0);           // IFC_ENABLE
        byte[] baudBytes = new byte[4];
        baudBytes[0] = (byte) (baud & 0xFF);
        baudBytes[1] = (byte) ((baud >> 8) & 0xFF);
        baudBytes[2] = (byte) ((baud >> 16) & 0xFF);
        baudBytes[3] = (byte) ((baud >> 24) & 0xFF);
        int r1 = ctrl(0x41, 0x1E, 0, 0, baudBytes, 4);           // SET_baudRATE
        int r2 = ctrl(0x41, 0x03, 0x0800, 0, null, 0);      // SET_LINE_CTL 8N1
        int r3 = ctrl(0x41, 0x07, 0x0303, 0, null, 0);      // SET_MHS DTR+RTS
        log("[cp2102] init done, enable=" + r0 + " baud=" + r1
                + " line=" + r2 + " mhs=" + r3);
    }

    private void chWriteReg(int reg, int value) {
        ctrl(0x40, 0x9A, reg, value, null, 0);
    }

    private void initCh340() {
        ctrl(0x40, 0xA1, 0, 0, null, 0);                    // SERIAL_INIT
        // Baud divisor for 115200 (CH341 formula)
        int factor = 1532620800 / baud;
        int divisor = 3;
        while (factor > 0xFFF0) { factor >>= 3; divisor--; }
        if (factor > 0xFF00) factor = 0xFF00;
        int a = (factor & 0xFF00) | divisor;
        int b = factor & 0xFF;
        chWriteReg(0x1312, a);
        chWriteReg(0x0F2C, b);
        chWriteReg(0x2518, 0xC3);                           // LCR: RX+TX enable, 8N1
        ctrl(0x40, 0xA4, 0x9F, 0, null, 0);                 // MODEM_CTRL DTR+RTS (active low)
        log("[ch340] init done (baud regs a=0x" + Integer.toHexString(a)
                + " b=0x" + Integer.toHexString(b) + "). If text is garbled, "
                + "this chip init may need adjustment - send Problem Report.");
    }

    private void initFtdi() {
        ctrl(0x40, 0, 0, 0, null, 0);                       // RESET
        ctrl(0x40, 3, Math.max(1, 3000000 / baud), 0, null, 0); // SET_BAUDRATE divisor=3MHz/baud
        ctrl(0x40, 4, 8, 0, null, 0);                       // SET_DATA 8N1
        ctrl(0x40, 1, 0x0303, 0, null, 0);                  // MODEM_CTRL DTR+RTS
        ctrl(0x40, 2, 0, 0, null, 0);                       // FLOW_CTRL off
        log("[ftdi] init done.");
    }

    private void initCdc() {
        int r1 = ctrl(0x21, 0x20, 0, 0, lineCoding(), 7);
        int r2 = ctrl(0x21, 0x22, 3, 0, null, 0);
        log("[cdc] generic init, lineCoding=" + r1 + " controlLines=" + r2);
    }

    // ============================================================ serial IO
    private boolean writeBytes(byte[] data) {
        synchronized (writeLock) {
            UsbDeviceConnection c = conn;
            UsbEndpoint out = epOut;
            if (c == null || out == null || !connected) return false;
            try {
                int sent = c.bulkTransfer(out, data, data.length, 1000);
                return sent == data.length;
            } catch (Throwable t) {
                log("[usb] Write error: " + t);
                return false;
            }
        }
    }

    private void startReader() {
        if (readerThread != null && readerThread.isAlive()) return;
        readerThread = new Thread(new Runnable() {
            @Override public void run() {
                byte[] buf = new byte[512];
                while (true) {
                    UsbDeviceConnection c = conn;
                    UsbEndpoint in = epIn;
                    if (c == null || in == null || !connected) {
                        try { Thread.sleep(200); } catch (Throwable ignored) { }
                        if (isFinishing()) return;
                        continue;
                    }
                    int n;
                    try {
                        int readSize = (device != null
                                && device.getVendorId() == 0x0403) ? 64 : buf.length;
                        n = c.bulkTransfer(in, buf, readSize, 100);
                    } catch (Throwable t) {
                        log("[usb] Read error: " + t);
                        n = -1;
                    }
                    if (n > 0) {
                        int off = 0;
                        int len = n;
                        // FTDI prepends 2 modem-status bytes per packet.
                        if (device != null && device.getVendorId() == 0x0403 && n > 2) {
                            off = 2;
                            len = n - 2;
                        }
                        String text = new String(buf, off, len, StandardCharsets.UTF_8);
                        rxBytes += len;
                        lastRxAt = System.currentTimeMillis();
                        synchronized (rxLock) {
                            rxTail = (rxTail + text);
                            if (rxTail.length() > 8000) {
                                rxTail = rxTail.substring(rxTail.length() - 8000);
                            }
                            rxLock.notifyAll();
                        }
                        logSerial(text);
                        feedEngine(text);
                    } else if (n < 0) {
                        // Likely unplugged; watchdog will rescan if armed.
                        try { Thread.sleep(300); } catch (Throwable ignored) { }
                    }
                }
            }
        }, "serial-reader");
        readerThread.setDaemon(true);
        readerThread.start();
    }

    private void sendCommand(String cmd) {
        if (cmd == null) return;
        cmd = cmd.trim();
        if (cmd.isEmpty()) return;
        if (cmd.equals("9")) {
            log("[blocked] Menu 9 = bootloader - NEVER sent.");
            setDiag("Menu 9 is the bootloader. It is never sent.");
            return;
        }
        if (!connected) {
            log("[warn] Not connected - tap Connect / Scan first. Command not sent: " + cmd);
            scanUsb(true);
            return;
        }
        log(">>> " + cmd);
        boolean ok = writeBytes((cmd + "\r").getBytes(StandardCharsets.UTF_8));
        if (!ok) log("[error] Command write failed: " + cmd);
    }

    // ============================================================ engine
    private static boolean has(String text, String... patterns) {
        for (String p : patterns) if (text.contains(p)) return true;
        return false;
    }

    private static final Pattern CHOOSED = Pattern.compile(
            "(?:choosed|chosed|chooed|coosed|hoosed|osed|chose)\\s*([1-9])");
    private static final String[] PROMPT = {"mt7620 #", "mt7620#", "mt720 #", "mt760 #", "mt762 #",
            "mt7621 #", "mt7628 #", "mt7986 #", "ipq807x #", "ipq6000 #", "ipq5018 #",
            "u-boot #", "root@xiaoqiang", "root@openwrt"};
    private static final String[] SUCCESS = {"uncompressing kernel", "uncomprssing",
            "mounted root", "starting kernel", "sarting kernel",
            "linux version 3.4", "vfs: mounted"};
    private static final String[] PANIC = {"kernel panic", "unable to mount root",
            "no filesystem could mount"};
    private static final String[] BAD_CRC = {"bad data crc", "bad dta crc",
            "ad data crc", "ba data crc"};
    private static final String[] KERNEL2 = {"verifying kernel2", "verifying kenel2",
            "erifying kernel2", "booting image at bc600000",
            "booting system", "boting system"};
    private static final String[] TERMINATED = {"terminated", "erminaed",
            "erminated", "terminatd", "erminat", "teminat", "ermina"};
    private static final String[] FILENAME_P = {"filename", "ilenam", "filenam",
            "ernel filename"};

    private boolean menuAllowed(int m) {
        if (profile.menuStyle == 1) return m >= 1 && m <= 4;
        if (profile.menuStyle == 0) return m == 1; // unknown: RAM catch only
        return false; // no numbered menu on this model
    }

    private void armMenu(int m) {
        if (!menuAllowed(m)) {
            String why = profile.menuStyle == 2
                ? profile.name + " has no numbered U-Boot menu. Use terminal/manual commands + vendor recovery."
                : "Model unknown - flash/boot/cmd menus blocked. Select your model first (Model button), or Menu 1 RAM only.";
            log("[blocked] Menu " + m + " not allowed for " + profile.id + ". " + why);
            setDiag(why);
            return;
        }
        if (m == 2 && !(armed && mode == m)) {
            confirmFlash();
            return;
        }
        armMenuNow(m);
    }

    private void confirmFlash() {
        final EditText sizeEdit = new EditText(this);
        sizeEdit.setHint("File size in bytes");
        sizeEdit.setInputType(InputType.TYPE_CLASS_NUMBER);
        String fname = filenameEdit == null ? "" : filenameEdit.getText().toString().trim();
        new AlertDialog.Builder(this)
            .setTitle("FLASH write - check first")
            .setMessage("Model: " + profile.name + " (" + profile.soc + ")\n"
                + "File (served by PC TFTP): " + fname + "\n"
                + "Menu 2 WRITES FLASH. " + profile.note + "\n"
                + "Enter exact file size in bytes. Max allowed: " + profile.flashMax + " bytes.")
            .setView(sizeEdit)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Flash", new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int w) {
                    safe("flash-confirm", new Runnable() {
                        @Override public void run() {
                            String fname2 = filenameEdit == null ? ""
                                : filenameEdit.getText().toString().trim().toLowerCase(Locale.US);
                            long size = -1;
                            try { size = Long.parseLong(sizeEdit.getText().toString().trim()); }
                            catch (Throwable ignored) { }
                            boolean extOk = fname2.endsWith(".bin") || fname2.endsWith(".trx")
                                || fname2.endsWith(".ubi") || fname2.endsWith(".img");
                            if (!extOk) {
                                log("[blocked] Flash file name must end .bin/.trx/.ubi/.img: " + fname2);
                                setDiag("Flash blocked: bad file name. Check File field.");
                                return;
                            }
                            if (size <= 0 || size > profile.flashMax) {
                                log("[blocked] Flash size " + size + " not in 1.."
                                    + profile.flashMax + " for " + profile.id
                                    + ". Oversize Menu 2 file overlaps next partition and corrupts it.");
                                setDiag("Flash blocked: size must be 1.." + profile.flashMax + " bytes for " + profile.id + ".");
                                return;
                            }
                            log("[auto] Flash check OK: " + profile.id + " file=" + fname2
                                + " size=" + size + " max=" + profile.flashMax);
                            armMenuNow(2);
                        }
                    });
                }
            })
            .show();
    }

    private void showModelDialog() {
        final String[] names = new String[PROFILES.length];
        for (int i = 0; i < PROFILES.length; i++) {
            names[i] = PROFILES[i].name + " - " + PROFILES[i].soc;
        }
        new AlertDialog.Builder(this)
            .setTitle("Select router model")
            .setItems(names, new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int which) {
                    safe("model-select", new Runnable() {
                        @Override public void run() {
                            selectProfile(PROFILES[which], true);
                        }
                    });
                }
            })
            .show();
    }

    private void selectProfile(Profile pf, boolean manual) {
        profile = pf;
        profileManual = manual && !"AUTO".equals(pf.id);
        baud = pf.baud;
        log("[app] Model " + (manual ? "selected" : "AUTO-DETECTED") + ": "
            + pf.name + " (" + pf.soc + ") baud " + pf.baud
            + " router " + pf.routerIp + " server " + pf.serverIp + ". " + pf.note);
        setDiag(pf.name + ": " + pf.note);
        ui.post(new Runnable() {
            @Override public void run() {
                try {
                    if (filenameEdit != null) filenameEdit.setText(pf.defFile);
                } catch (Throwable ignored) { }
            }
        });
        if (connected && device != null) {
            initChip(device.getVendorId(), device.getProductId());
            log("[app] Adapter re-initialized at " + baud + " baud.");
        }
        updateMenuButtons();
    }

    private void cycleBaud() {
        int[] bauds = {115200, 57600, 9600, 38400, 230400};
        int next = bauds[0];
        for (int i = 0; i < bauds.length; i++) {
            if (bauds[i] == baud) next = bauds[(i + 1) % bauds.length];
        }
        baud = next;
        log("[app] Baud set to " + baud + " 8N1 (garbled text = wrong baud).");
        if (connected && device != null) {
            initChip(device.getVendorId(), device.getProductId());
        }
        updateMenuButtons();
    }

    private void autoDetectModel(String lower) {
        for (Profile pf : PROFILES) {
            if (pf.detect.length == 0) continue;
            for (String pat : pf.detect) {
                if (!lower.contains(pat)) continue;
                if ("AUTO".equals(profile.id) || "GENERIC".equals(profile.id)) {
                    selectProfile(pf, false);
                } else if (!pf.id.equals(profile.id)) {
                    log("[warn] Boot log looks like " + pf.id + " but model is set to "
                        + profile.id + ". Check Model button - wrong model = wrong flash!");
                    setDiag("Warning: log looks like " + pf.id + ", selected " + profile.id + ".");
                }
                return;
            }
        }
    }

    private void armMenuNow(int m) {
        if (armed && mode == m) {
            disarm("Menu " + m + " tapped again");
            return;
        }
        mode = m;
        armed = true;
        armedAt = System.currentTimeMillis();
        digitSent = 0;
        ySent = 0;
        inputCount = 0;
        promptSeen = false;
        badCrcNoted = false;
        successNoted = false;
        engineState = connected ? "CATCHING" : "WAITING-ADAPTER";
        synchronized (engineLock) { rxBuf = ""; }
        log("[auto] Menu " + m + " ARMED - sending '" + m + "' 25x/sec over TTL "
                + "until detected. Power the router OFF, then ON.");
        if (m == 2) {
            log("[auto] Menu 2 = FLASH (" + profile.id + "). TFTP file is served by the PC app "
                    + "(LAN cable PC -> router LAN, PC IP " + profile.serverIp + "). "
                    + "Do not power off while writing.");
        }
        if (m == 1) {
            log("[auto] Menu 1 = RAM load only (no flash write). "
                    + "TFTP file is served by the PC app.");
        }
        setDiag("Menu " + m + " ARMED. Power router OFF, then ON. "
                + "Watch Digit sent counter and RX bytes.");
        acquireWakeLock();
        try {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } catch (Throwable ignored) { }
        updateMenuButtons();
        scanUsb(false);
        startFlood();
    }

    private void disarm(String reason) {
        if (armed) log("[auto] Disarmed (" + reason + ").");
        armed = false;
        engineState = "IDLE";
        releaseWakeLock();
        try {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } catch (Throwable ignored) { }
        updateMenuButtons();
    }

    private void startFlood() {
        if (floodThread != null && floodThread.isAlive()) return;
        floodThread = new Thread(new Runnable() {
            @Override public void run() {
                while (true) {
                    try {
                        if (!armed) {
                            Thread.sleep(100);
                            continue;
                        }
                        if ("CATCHING".equals(engineState) && connected) {
                            if (writeBytes(new byte[]{(byte) ('0' + mode)})) {
                                digitSent++;
                            }
                            Thread.sleep(DIGIT_INTERVAL_MS);
                        } else if ("CONFIRM".equals(engineState) && connected) {
                            if (writeBytes(new byte[]{'y'})) ySent++;
                            Thread.sleep(Y_INTERVAL_MS);
                        } else {
                            Thread.sleep(50);
                        }
                    } catch (Throwable t) {
                        log("[error] flood thread: " + t);
                        try { Thread.sleep(200); } catch (Throwable ignored) { }
                    }
                }
            }
        }, "menu-flood");
        floodThread.setDaemon(true);
        floodThread.start();
    }

    private void feedEngine(String text) {
        safe("engine", new Runnable() {
            @Override public void run() {
                synchronized (engineLock) {
                    String lower = text.toLowerCase(Locale.US);
                    autoDetectModel(lower);
                    if (has(lower, PROMPT) && !promptSeen) {
                        promptSeen = true;
                        log("[auto] U-Boot/Linux prompt detected - commands ready.");
                        setDiag("U-Boot prompt ready. Use Menu 4 command buttons "
                                + "or AUTO boot-flag fix.");
                    }
                    if (!armed) return;
                    rxBuf = (rxBuf + lower);
                    if (rxBuf.length() > 6000) {
                        rxBuf = rxBuf.substring(rxBuf.length() - 6000);
                    }
                    String buf = rxBuf;

                    if (has(buf, PANIC)) {
                        engineState = "FAILED";
                        log("[error] Kernel panic / root mount failed - STOP. "
                                + "Copy Problem Report and send it. Do not reflash blindly.");
                        setDiag("Kernel panic detected. Copy Problem Report.");
                        disarm("kernel panic");
                        return;
                    }

                    // Boot success can appear even while catching (menu missed,
                    // router booted by itself) - stop flooding into Linux.
                    if (has(buf, SUCCESS) && !successNoted) {
                        successNoted = true;
                        engineState = "DONE";
                        log("[success] Padavan/Linux boot detected. Flooding stopped. "
                                + "Check Wi-Fi / admin page " + profile.routerIp + ".");
                        setDiag("SUCCESS - Linux booted. Check Wi-Fi / " + profile.routerIp + ".");
                        vibrate();
                        disarm("boot success");
                        return;
                    }
                    if (has(buf, BAD_CRC) && !badCrcNoted) {
                        badCrcNoted = true;
                        log("[info] kernel1 Bad Data CRC - expected with mi.trx "
                                + "(overlap). Wait for kernel2 boot.");
                    }
                    if (has(buf, KERNEL2)) {
                        log("[auto] kernel2 verifying / booting...");
                        rxBuf = "";
                        if ("CATCHING".equals(engineState)
                                || "CONFIRM".equals(engineState)) {
                            engineState = "BOOTING";
                        }
                        return;
                    }

                    if ("CATCHING".equals(engineState)
                            || "WAITING-ADAPTER".equals(engineState)) {
                        Matcher matcher = CHOOSED.matcher(buf);
                        if (matcher.find()) {
                            int chosen = Integer.parseInt(matcher.group(1));
                            rxBuf = "";
                            if (chosen == 9) {
                                engineState = "FAILED";
                                log("[blocked] Menu 9 detected - bootloader, NEVER. "
                                        + "Power off the router.");
                                disarm("menu 9");
                                return;
                            }
                            if (chosen != mode) {
                                log("[warn] Menu " + chosen + " detected, wanted "
                                        + mode + " - re-arming, power cycle the router.");
                                engineState = "CATCHING";
                                return;
                            }
                            log("[auto] Menu " + mode + " DETECTED after "
                                    + digitSent + " digit sends. Flooding stopped.");
                            vibrate();
                            if (mode == 1 || mode == 2) {
                                engineState = "CONFIRM";
                                log("[auto] Answering Y/N with 'y'...");
                                writeBytes(new byte[]{'y'});
                                ySent++;
                            } else if (mode == 3) {
                                engineState = "BOOTING";
                                log("[auto] Menu 3 - booting from flash. "
                                        + "Bad Data CRC on kernel1 is expected, "
                                        + "wait for kernel2.");
                            } else {
                                engineState = "PROMPT";
                                log("[auto] Menu 4 - command line coming. Wait for prompt.");
                            }
                            return;
                        }
                        if (mode == 4 && has(buf, PROMPT)) {
                            engineState = "PROMPT";
                            rxBuf = "";
                        }
                        return;
                    }

                    if ("CONFIRM".equals(engineState)) {
                        if (buf.contains("input") || buf.contains("iput")
                                || buf.contains("nput") || has(buf, FILENAME_P)) {
                            engineState = "INPUTS";
                            // fall through to INPUTS handling below with same buf
                        } else {
                            return;
                        }
                    }

                    if ("INPUTS".equals(engineState)) {
                        long now = System.currentTimeMillis();
                        if (now - lastInputAnswerAt < 250) return;
                        boolean filenamePrompt = has(buf, FILENAME_P);
                        boolean inputPrompt = buf.contains("input")
                                || buf.contains("iput") || buf.contains("nput")
                                || buf.contains("inpu");
                        if (filenamePrompt && inputCount >= 2) {
                            answerInput(true);
                        } else if (inputPrompt || filenamePrompt) {
                            answerInput(false);
                        }
                        return;
                    }

                    if ("TRANSFER".equals(engineState)
                            || "BOOTING".equals(engineState)) {
                        if (has(buf, TERMINATED) && "TRANSFER".equals(engineState)) {
                            log("[warn] Operation terminated - re-arming Menu "
                                    + mode + ". Power cycle the router, it will "
                                    + "be caught again automatically.");
                            inputCount = 0;
                            rxBuf = "";
                            engineState = "CATCHING";
                        }
                        return;
                    }
                }
            }
        });
    }

    private void answerInput(boolean isFilename) {
        // Caller holds engineLock.
        lastInputAnswerAt = System.currentTimeMillis();
        rxBuf = "";
        byte[] clear = new byte[16];
        java.util.Arrays.fill(clear, (byte) 8); // backspaces clear stray flood chars
        if (isFilename || inputCount >= 2) {
            String name = profile.defFile;
            try {
                if (filenameEdit != null) {
                    String t = filenameEdit.getText().toString().trim();
                    if (!t.isEmpty()) name = t;
                }
            } catch (Throwable ignored) { }
            engineState = "TRANSFER";
            log("[auto] Input 3 (filename) -> " + name
                    + " - TFTP transfer should start (PC app serves the file).");
            writeBytes(concat(clear, (name + "\r").getBytes(StandardCharsets.UTF_8)));
        } else {
            inputCount++;
            String def = inputCount == 1 ? profile.routerIp : profile.serverIp;
            log("[auto] Input " + inputCount + " -> Enter (default " + def + ")");
            writeBytes(concat(clear, new byte[]{'\r'}));
        }
    }

    private static byte[] concat(byte[] a, byte[] b) {
        byte[] out = new byte[a.length + b.length];
        System.arraycopy(a, 0, out, 0, a.length);
        System.arraycopy(b, 0, out, a.length, b.length);
        return out;
    }

    private void vibrate() {
        try {
            android.os.Vibrator v = (android.os.Vibrator)
                    getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null) v.vibrate(200);
        } catch (Throwable ignored) { }
    }

    private void acquireWakeLock() {
        try {
            if (wakeLock == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    wakeLock = pm.newWakeLock(
                            PowerManager.PARTIAL_WAKE_LOCK, "mirouter3:serial17");
                    wakeLock.setReferenceCounted(false);
                }
            }
            if (wakeLock != null && !wakeLock.isHeld()) {
                wakeLock.acquire(30 * 60 * 1000L);
            }
        } catch (Throwable t) {
            log("[warn] WakeLock failed: " + t);
        }
    }

    private void releaseWakeLock() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        } catch (Throwable ignored) { }
    }

    // ============================================================ auto fix
    private int rxTailLength() {
        synchronized (rxLock) { return rxTail.length(); }
    }

    private boolean waitForRx(String[] patterns, long timeoutMs, int sinceLen) {
        long deadline = System.currentTimeMillis() + timeoutMs;
        synchronized (rxLock) {
            while (System.currentTimeMillis() < deadline) {
                String tail = rxTail.toLowerCase(Locale.US);
                String fresh = tail.length() >= sinceLen
                        ? tail.substring(sinceLen) : tail;
                if (has(fresh, patterns)) return true;
                try {
                    rxLock.wait(200);
                } catch (Throwable ignored) {
                    return false;
                }
            }
        }
        return false;
    }

    private void startAutoBootFlagFix() {
        if (!"R3".equals(profile.id)) {
            log("[blocked] AUTO boot-flag fix is R3-only (current: " + profile.id
                + "). Flag values differ per model - use manual commands for your model.");
            setDiag("AUTO boot-flag fix: R3 only. Current model " + profile.id + ".");
            return;
        }
        if (!connected) {
            log("[warn] Not connected - tap Connect / Scan first.");
            scanUsb(true);
            return;
        }
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                safe("auto-boot-flag-fix", new Runnable() {
                    @Override public void run() {
                        log("[auto] Boot-flag fix starting - checking for U-Boot prompt...");
                        int mark = rxTailLength();
                        writeBytes(new byte[]{'\r'});
                        if (!waitForRx(PROMPT, 4000, mark)) {
                            log("[error] No U-Boot prompt. First tap Menu 4, "
                                    + "power cycle the router, wait for the prompt, "
                                    + "then tap AUTO boot-flag fix again.");
                            setDiag("No U-Boot prompt yet. Menu 4 first, then AUTO fix.");
                            return;
                        }
                        for (int i = 0; i < BOOT_FLAG_COMMANDS.length - 1; i++) {
                            String cmd = BOOT_FLAG_COMMANDS[i];
                            mark = rxTailLength();
                            log(">>> " + cmd);
                            writeBytes((cmd + "\r").getBytes(StandardCharsets.UTF_8));
                            if (cmd.equals("saveenv")) {
                                boolean saving = waitForRx(
                                        new String[]{"aving"}, 5000, mark);
                                boolean done = waitForRx(
                                        new String[]{"done", "doe", "don"}, 10000, mark);
                                if (saving && done) {
                                    log("[auto] Saving Environment to NAND... Done - saved!");
                                } else {
                                    log("[error] saveenv Done not seen - NOT sending "
                                            + "reset. Copy Problem Report and send it.");
                                    setDiag("saveenv did not confirm Done. "
                                            + "Copy Problem Report.");
                                    return;
                                }
                            } else if (!waitForRx(PROMPT, 5000, mark)) {
                                log("[error] Prompt did not return after '" + cmd
                                        + "' - stopped, nothing else sent.");
                                return;
                            }
                        }
                        log(">>> reset");
                        writeBytes("reset\r".getBytes(StandardCharsets.UTF_8));
                        log("[success] Boot-flag fix done - router should now boot "
                                + "directly from kernel2/Padavan. Watch the boot log.");
                        setDiag("Boot-flag fix done. Watch boot log / Wi-Fi.");
                        vibrate();
                    }
                });
            }
        }, "auto-boot-flag-fix");
        t.setDaemon(true);
        t.start();
    }
}
