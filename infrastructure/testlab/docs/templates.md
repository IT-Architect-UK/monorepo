# The golden template

Every Windows server of the lab, apart from the domain controllers, CA01 and
WSUS01, is a clone of one template. The template is Windows Server 2025 as
Microsoft ships it, with as little changed as possible. Security settings are
not in it: they come from group policies, so the usual tools (`gpresult`,
Group Policy Results) show where each one comes from, and there is no local
policy to work out.

```bash
~/monorepo/infrastructure/testlab/lab.sh templates
```

It takes one to two hours. It needs the network and identity phases, and
touches nothing in the lab except its own build, test server and templates. It
does go over the lab's firewall rules, because the build address has to be let
through.

## What is different from stock Windows

This is the whole list.

| Setting | Value | Setting in `lab.yml` |
|---------|-------|----------------------|
| Date, time and number formats, system locale, keyboard | UK | `lab_windows_*_locale` |
| Time zone | London | `lab_windows_timezone` |
| "Express settings" question of Windows Setup | Declined | |
| C: | 100 GB, without the separate recovery partition | `lab_windows_os_disk_gb` |
| D: | 20 GB, called "Apps & Data" | `lab_windows_data_disk_gb`, `lab_windows_data_volume_label` |
| DVD drive | Z: | `lab_windows_dvd_drive_letter` |
| VMware Tools | 13.1.6 | `lab_vmware_tools_version` |
| IPv6 | Off (`DisabledComponents` = 0xFF) | `lab_disable_ipv6` |
| Build log | `D:\BuildLogs\template.log` | |

Remote Desktop is off, as in stock Windows, and Windows updates are not in it.
Both come after a server is made: updates from WSUS, Remote Desktop from a
group policy.

What belongs to one server is set on that server when it first starts: its
name, address, DNS servers, a random Administrator password, and WinRM over
HTTPS with one firewall rule (`Lab-WinRM-HTTPS-In`) that lets in only the
control node.

## How it is made

1. **Check.** If the newest template was made of the same ISO, VMware Tools,
   settings and code, there is nothing to do and the run ends here.
2. **Build.** A server is installed from the ISO. Before anything is changed,
   it records how Setup left Windows.
3. **Sysprep.** What the build left behind is removed, Sysprep takes the
   server's identity out of Windows, and the result becomes a *candidate*
   template in the lab's Build folder.
4. **Test.** A server is made from the candidate the way every later server
   is, tested and deleted.
5. **Release.** If every test passed, the candidate moves to the Templates
   folder. The two newest are kept (`lab_template_keep`). If a test failed, the
   candidate stays where it is and the previous template stays in use.

## What is tested

| Test | Passes when |
|------|-------------|
| Own identity | The server has its own name, address and password, and another security ID than the build server |
| Drives | D: is the data disk, and the DVD drive is Z: |
| VMware Tools | It runs, in the wanted version |
| VMware drivers | The network and display adapters work with VMware's own drivers |
| IPv6 | It is still off after Sysprep |
| UK settings | System locale and time zone survived Sysprep |
| Clean start | The server restarted, nothing of the build is left on it, and the desktop did not crash |
| Stock Windows | Nothing differs from the record of step 2 that is not expected |
| Domain | It joins the lab domain and leaves it again |

*Stock Windows* compares policy registry keys, security options and user
rights, the audit policy, firewall rules and profiles, services, and installed
roles and features. What may differ is listed, with the reason, in
`lab_template_expected_differences`
([defaults of the role](../../../automation/ansible/roles/lab_template/defaults/main.yml)).
Not compared: firewall rules and services that Windows makes for each user who
signs in, and settings outside those six areas. The full list of differences
of each template is on the control node, in `~/testlab-logs/templates/`.

## When something fails

Fix the cause and run the phase again. It starts by deleting what the failed
run left on. If the template itself was built and only a test failed, it
repeats the tests, not the build.

| Where it stops | What to look at |
|----------------|-----------------|
| Windows Setup | The console screenshot named in the message, in `~/testlab-logs/` |
| First start of the test server | The message has the server's last report, which comes through VMware Tools |
| Sysprep | The message has the server's last report and the end of Sysprep's own logs. They come through VMware Tools, because Sysprep takes the network and the password away |
| Stock Windows | The summary lists each difference. Either the change should not be there, or it belongs on the list of expected ones |

## Settings

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_template_edition` | `desktop` | `desktop` (Desktop Experience) or `core` (Server Core) |
| `lab_template_keep` | `2` | Templates of each edition to keep |
| `lab_template_build_ip` | the last lab address on VLAN 9 | Address of the build and test servers |
| `lab_vmware_tools_version` | `13.1.6` | VMware Tools to install |
| `lab_iso_vmware_tools_windows` | empty | An ISO of your own in the ISO library, instead of the download |

All of them are in `lab.yml`; override them in `local.yml`.

VMware Tools comes from Broadcom's public download site over HTTPS. The build
server checks that the installer is unaltered and signed by Broadcom or VMware
before it runs it. It has no internet access, so it may not know the root
certificate the signature leads up to; that is logged and does not stop the
build.

Windows is installed with Microsoft's public setup key for volume licences, and
is not activated.

## Remove the templates

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy templates
```

Deletes the templates and anything a failed run left behind. Servers made from
a template are full copies and are not affected.
