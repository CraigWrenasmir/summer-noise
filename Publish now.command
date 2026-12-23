#!/bin/zsh
cd -- "${0:A:h}"
export PATH="/opt/homebrew/bin:$PATH"
/usr/bin/python3 publish.py
echo
echo "Done. New songs take a minute or two to show on the page."
