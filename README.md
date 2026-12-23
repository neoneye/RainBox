# RainBox

The web page of [RainBox](https://github.com/neoneye/rainbox-code), a personal assistant that runs on local models. It is
published at <https://neoneye.github.io/rainbox/>.

**[Screenshots](https://neoneye.github.io/rainbox/documentation/screenshots/)** · **[Documentation](https://neoneye.github.io/rainbox/documentation/)**

- The code is in [neoneye/rainbox-code](https://github.com/neoneye/rainbox-code).
- The documentation is in [neoneye/rainbox-docs](https://github.com/neoneye/rainbox-docs).

## How it is published

The workflow `.github/workflows/pages.yml` builds the page with Jekyll and the documentation with
[Zensical](https://zensical.org/), puts the documentation in the folder `documentation`, and publishes both. It runs on
every push here, once a day to pick up changes to the documentation, and when it is started by hand under Actions.

`index.html` is the page. To see it before pushing, open the file in a browser.

The published page counts visits with Google Analytics, from a short script in the head of `index.html`. It stays off
anywhere but `neoneye.github.io`. The documentation has the same script.

`sitemap.xml` is the sitemap to give to search engines. It lists two others: `sitemap-page.xml`, with the page's one
address, and the documentation's own, which its build writes with every page in it.

## License

MIT, see [LICENSE](LICENSE).
