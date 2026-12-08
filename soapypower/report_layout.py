"""Measured figure captions: preserve every word while respecting the page margins."""


def figure_text(fig, x, y, text, *, right=.97, wrap=True, **kwargs):
    artist = fig.text(x, y, text, **kwargs)
    renderer = fig.canvas.get_renderer()
    available = fig.bbox.width * (right - x)
    if available <= 0:
        raise ValueError('Text requires a positive page width')
    properties = artist.get_fontproperties()

    def width(value):
        return renderer.get_text_width_height_descent(value, properties, ismath=False)[0]

    if not wrap:
        measured = max((width(line) for line in text.split('\n')), default=0)
        if measured > available:
            artist.set_fontsize(artist.get_fontsize() * available / measured * .99)
        return artist
    lines = []
    for paragraph in text.split('\n'):
        line = ''
        for word in paragraph.split():
            candidate = (line + ' ' + word).lstrip()
            if line and width(candidate) > available:
                lines.append(line)
                line = ''
            # Long identifiers must also fit; split them without losing characters.
            if width(word) > available:
                for character in word:
                    if line and width(line + character) > available:
                        lines.append(line)
                        line = ''
                    line += character
            else:
                line = (line + ' ' + word).lstrip()
        lines.append(line)
    artist.set_text('\n'.join(lines))
    return artist
