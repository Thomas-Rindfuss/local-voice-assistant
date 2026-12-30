# Follow-up listening on the Echo Dot

**This is optional.** Without it everything else works, and you say "Hey Jarvis" before each request.

**Use it only with this assistant,** not with Home Assistant over Wyoming, which may not expect a new request while it is still
working on an answer.

With it:

- The Dot listens for 5 more seconds after each reply.
- Its ring stays lit while the assistant is still working on the answer.
- "Hey Jarvis" and the button also work during that time: they drop that answer and start a new request. If that happens at the
  very moment the answer begins, the new request can get lost, and you say it again.

The official [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) can't do that in Wyoming mode, so
[follow-up-listening.patch](follow-up-listening.patch) adds it. The main README explains
[how it works](../../README.md#follow-up-listening).

## What you need

- An Echo Dot 2nd gen that already runs echo-dot-assist and works with this assistant. No second unlock is needed.
- The copy of echo-dot-assist you installed it from. Its `secrets/update.key` signs updates for your Dot, and the Dot
  refuses any other. Never share that file.
- Linux, or Ubuntu in WSL on Windows, with `git`, `make`, `unzip`, `curl` and Python 3.
- The [Android NDK r21e for Linux](https://dl.google.com/android/repository/android-ndk-r21e-linux-x86_64.zip) (a download
  of about 1 GB), unpacked so that `toolchain/android-ndk-r21e` exists in the echo-dot-assist folder.

You need to be comfortable with a Linux command line. There is no ready-made build here.

## Steps

In Linux, in the echo-dot-assist folder:

1. Add the change. It was made for commit `e84835b`, the only one it was tested with. It still applied to the newest version on
   29 December 2026. If you added our earlier version, undo it first with `git checkout src/hassmic`, which removes any other
   changes of your own there too.

   ```sh
   git apply /path/to/follow-up-listening.patch
   ```

2. Build it for the Dot 2. `STUBS=1` builds without Amazon's firmware files.

   ```sh
   make DEVICE=biscuit STUBS=1
   ```

3. Sign it and send it over Wi-Fi:

   ```sh
   export DEVICE=biscuit
   sh scripts/bundle.sh secrets/update.key "$(make -s version)"
   python3 scripts/otatool.py push <address of the Dot> 28929 build/biscuit/hassmic.bundle build/biscuit/hassmic.bundle.sig
   ```

   If it says `hassmic_rcpi.ko` is missing, copy that file from the `build/biscuit` folder of your first install.

The Dot tests the new version when it starts, and goes back to the old one by itself if that fails. An official update later
removes the change, and you would do these steps again.

The first version, with only the listening, runs on two Echo Dots, 2nd gen. The version with the ring has been tried on one of them, except
for the button, which has only been tested in the simulation on a PC.
Neither has been tried on other Echos.

## Licence

The patch changes echo-dot-assist and contains parts of it, so that project's licence applies:

> MIT License
>
> Copyright (c) 2026 Julian Imhof
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

The added lines are by Thomas Rindfuss, under the same licence.
