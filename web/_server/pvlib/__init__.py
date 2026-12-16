"""Minimal stand-in for pvlib used only by the online (Vercel) upload service, to stay under the 500 MB
function size limit. It provides the two solar-geometry formulas the checks need (Spencer 1971, as in
pvlib.solarposition, BSD-3 licence). The clear-sky features of the 'extended' feature set are not
available online, so online uploads use the 'basic' feature set."""
