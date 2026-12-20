# roccat-cli: install, test and packaging helpers.
NAME    := roccat-cli
VERSION := $(shell sed -n 's/^VERSION = "\(.*\)"/\1/p' roccat)

PREFIX       ?= /usr/local
BINDIR       ?= $(PREFIX)/bin
MANDIR       ?= $(PREFIX)/share/man
UDEVRULESDIR ?= /etc/udev/rules.d
PYTHON       ?= python3
INSTALL      ?= install

DISTFILES := roccat roccat-nyth roccat-arvo man 70-roccat-cli.rules Makefile $(NAME).spec \
             README.md CHANGELOG.md LICENSE examples tests

.PHONY: all check install uninstall dist srpm rpm clean

all:
	@echo "Nothing to build. Targets: check, install, uninstall, dist, srpm, rpm."

check:
	$(PYTHON) -W error::ResourceWarning -m unittest discover -s tests

install:
	$(INSTALL) -Dm755 roccat $(DESTDIR)$(BINDIR)/roccat
	ln -sf roccat $(DESTDIR)$(BINDIR)/roccat-nyth
	ln -sf roccat $(DESTDIR)$(BINDIR)/roccat-arvo
	$(INSTALL) -d $(DESTDIR)$(MANDIR)/man1 $(DESTDIR)$(MANDIR)/man5
	$(INSTALL) -m644 man/roccat.1 man/roccat-nyth.1 man/roccat-arvo.1 $(DESTDIR)$(MANDIR)/man1/
	$(INSTALL) -m644 man/roccat-profiles.5 $(DESTDIR)$(MANDIR)/man5/
	$(INSTALL) -Dm644 70-roccat-cli.rules $(DESTDIR)$(UDEVRULESDIR)/70-roccat-cli.rules

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/roccat $(DESTDIR)$(BINDIR)/roccat-nyth $(DESTDIR)$(BINDIR)/roccat-arvo
	rm -f $(DESTDIR)$(MANDIR)/man1/roccat.1 $(DESTDIR)$(MANDIR)/man1/roccat-nyth.1 \
	      $(DESTDIR)$(MANDIR)/man1/roccat-arvo.1 $(DESTDIR)$(MANDIR)/man5/roccat-profiles.5
	rm -f $(DESTDIR)$(UDEVRULESDIR)/70-roccat-cli.rules

# Source tarball with the top-level directory rpmbuild's %autosetup expects.
dist:
	tar --owner=0 --group=0 --exclude=__pycache__ --transform 'flags=r;s,^,$(NAME)-$(VERSION)/,' \
	    -czf $(NAME)-$(VERSION).tar.gz $(DISTFILES)

srpm: dist
	rpmbuild -bs $(NAME).spec --define "_sourcedir $(CURDIR)" --define "_srcrpmdir $(CURDIR)"

rpm: dist
	rpmbuild -bb $(NAME).spec --define "_sourcedir $(CURDIR)" --define "_rpmdir $(CURDIR)"

clean:
	rm -rf $(NAME)-*.tar.gz *.rpm noarch tests/__pycache__ __pycache__
