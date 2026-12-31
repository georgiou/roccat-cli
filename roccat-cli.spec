Name:           roccat-cli
Version:        2.1.2
Release:        1%{?dist}
Summary:        Command-line configuration for Roccat Nyth mice and Arvo keyboards

License:        GPL-2.0-or-later
URL:            https://github.com/georgiou/roccat-cli
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/%{name}-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  make
BuildRequires:  python3-devel >= 3.11
BuildRequires:  systemd-rpm-macros

Requires:       python3 >= 3.11
Requires:       systemd-udev

%description
roccat configures the Roccat Nyth mouse (profiles, CPI, polling rate,
sensitivity, lighting, button bindings and on-device macros) and the Roccat
Arvo keyboard (profiles, game mode and macro keys) from the command line.

It talks to the devices through hidraw feature reports and needs no kernel
module and no daemon. roccat-nyth and roccat-arvo are symlinks to roccat.
A udev rule gives the user logged in at the seat access to the devices.

The device protocol implementations are based on Stefan Achatz's work on
roccat-tools.


%prep
%autosetup


%build
# Nothing to build: one Python script using only the standard library.


%install
%make_install PREFIX=%{_prefix} MANDIR=%{_mandir} UDEVRULESDIR=%{_udevrulesdir}
%py3_shebang_fix %{buildroot}%{_bindir}/roccat


%check
# Runs every command against simulated devices; no hardware is needed.
make check PYTHON=%{python3}


%post
# Apply the new rule to devices that are already plugged in.
if [ -x %{_bindir}/udevadm ]; then
    %{_bindir}/udevadm control --reload >/dev/null 2>&1 || :
    %{_bindir}/udevadm trigger --subsystem-match=hidraw --action=change >/dev/null 2>&1 || :
fi


%files
%license LICENSE
%doc README.md CHANGELOG.md examples
%{_bindir}/roccat
%{_bindir}/roccat-nyth
%{_bindir}/roccat-arvo
%{_mandir}/man1/roccat.1*
%{_mandir}/man1/roccat-nyth.1*
%{_mandir}/man1/roccat-arvo.1*
%{_mandir}/man5/roccat-profiles.5*
%{_udevrulesdir}/70-roccat-cli.rules


%changelog
* Thu Dec 31 2026 Kostas Georgiou <k.georgiou@gmail.com> - 2.1.2-1
- Verify hidraw devices and transfers and reject invalid profile settings
- Validate Nyth backups and report macro verification failures
- Isolate Arvo state per keyboard and preserve successful partial writes
- Configure Packit for COPR releases and credit roccat-tools

* Sat Nov 14 2026 Kostas <k.georgiou@gmail.com> - 2.1.1-1
- Full man pages: roccat(1), roccat-nyth(1), roccat-arvo(1), roccat-profiles(5)

* Sat Nov 14 2026 Kostas <k.georgiou@gmail.com> - 2.1.0-1
- Initial package
