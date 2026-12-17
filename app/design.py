from base64 import b64encode
from html import escape
from pathlib import Path

import streamlit as st


def line_art(svg):
    data = svg.strip().replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ', 1)
    return f'<img alt="" src="data:image/svg+xml;base64,{b64encode(data.encode()).decode()}">'


def theme():
    st.html(Path(__file__).with_name("style.css"))
    icon = line_art("""
    <svg viewBox="0 0 32 32" fill="none" stroke="#cbdfbf" stroke-width="1.6" aria-hidden="true">
    <path d="M2 11 16 3 30 11H2ZM4 14H28M4 26H28M2 29H30M7 14V26M13 14V26M19 14V26M25 14V26"/>
    </svg>""")
    st.sidebar.html(f"""
    <div class="brand">{icon}<span>ConstructionLaw <b>AI</b></span></div>
    <div class="nav-label">Workspace</div>
    """)


def courthouse():
    # Architectural line drawing with an arcaded facade and domed towers.
    bays = "".join(f'<path transform="translate({x},0)" d="M0 148V119Q0 108 8 104Q16 108 16 119V148'
                   'M3 148V120Q3 112 8 109Q13 112 13 120V148M2 100V88Q8 79 14 88V100Z"/>'
                   for x in range(18, 341, 21))
    towers = []
    for x, size in [(62, .65), (302, .65), (127, .82), (247, .82), (187, 1.0)]:
        towers.append(f'<g transform="translate({x},148) scale({size}) translate(0,-148)">'
                      '<path fill="#f8f9f6" d="M-25 148V76H-30V70H-23V53Q-34 35 0 20Q34 35 23 53V70H30V76H25V148"/>'
                      '<path d="M0 20V6M-23 53H23M-24 57H24M-28 70H28M-25 80H25M-25 85H25M-25 103H25'
                      'M-17 53Q-22 35 0 20Q22 35 17 53M-6 53Q-10 36 0 20Q10 36 6 53'
                      'M-20 148V78M20 148V78M-15 148V124Q-15 113 0 106Q15 113 15 124V148'
                      'M-11 148V125Q-11 116 0 111Q11 116 11 125V148"/>'
                      + ''.join(f'<path transform="translate({i},0)" d="M-3 69V62Q0 56 3 62V69M-3 100V92Q0 86 3 92V100Z"/>'
                                for i in (-14, 0, 14)) + '</g>')
    return line_art('<svg viewBox="0 0 380 160" aria-hidden="true" fill="none" stroke="#49897b" stroke-width="1.1">'
            '<circle cx="275" cy="66" r="52" fill="#e7efdf" stroke="none"/>'
            '<path d="M6 151H374M10 148H370M10 76H369V80H10ZM12 103H367M12 100H367M13 80V148M365 80V148"/>'
            + bays + ''.join(towers) + '</svg>')


def banner(title, description, label="Tamil Nadu  /  Construction law"):
    st.html(f'<div class="banner"><div class="eyebrow">{escape(label)}</div>'
            f'<div class="headline" role="heading" aria-level="1">{escape(title)}</div>'
            f'<div class="desc">{escape(description)}</div>{courthouse()}</div>')
