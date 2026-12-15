using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Foundation;

namespace IIDXResourceViewer;

public sealed class WrapPanel : Panel
{
    public double Spacing { get; set; } = 6;
    public bool AlignRight { get; set; }

    protected override Size MeasureOverride(Size availableSize)
    {
        foreach (var child in Children) child.Measure(new Size(availableSize.Width, double.PositiveInfinity));
        return Layout(availableSize.Width, false);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        Layout(finalSize.Width, true);
        return finalSize;
    }

    private Size Layout(double availableWidth, bool arrange)
    {
        double rowWidth = 0, y = 0, rowHeight = 0, width = 0;
        int first = 0;
        for (int index = 0; index < Children.Count; index++) {
            var child = Children[index];
            if (child.Visibility == Visibility.Collapsed) continue;
            double childWidth = Math.Min(availableWidth, child.DesiredSize.Width);
            // WinUI rounds the final layout slot to physical pixels. Do not
            // break an extra row for subpixel differences at 125% display scale.
            if (rowWidth > 0 && rowWidth + Spacing + childWidth > availableWidth + .5) {
                if (arrange) ArrangeRow(first, index, availableWidth, rowWidth, rowHeight, y);
                width = Math.Max(width, rowWidth);
                y += rowHeight + Spacing;
                rowWidth = rowHeight = 0;
                first = index;
            }
            if (rowWidth > 0) rowWidth += Spacing;
            rowWidth += childWidth;
            rowHeight = Math.Max(rowHeight, child.DesiredSize.Height);
        }
        if (arrange) ArrangeRow(first, Children.Count, availableWidth, rowWidth, rowHeight, y);
        return new Size(Math.Max(width, rowWidth), y + rowHeight);
    }

    private void ArrangeRow(int first, int end, double availableWidth, double rowWidth, double rowHeight, double y)
    {
        double start = AlignRight ? Math.Max(0, availableWidth - rowWidth) : 0;
        double used = 0;
        for (int index = first; index < end; index++) {
            var child = Children[index];
            if (child.Visibility == Visibility.Collapsed) continue;
            double width = Math.Min(availableWidth, child.DesiredSize.Width);
            if (used > 0) used += Spacing;
            double spare = Math.Max(0, rowHeight - child.DesiredSize.Height);
            double offset = (child as FrameworkElement)?.VerticalAlignment switch {
                VerticalAlignment.Bottom => spare,
                VerticalAlignment.Center => spare / 2,
                _ => 0
            };
            child.Arrange(new Rect(start + used, y + offset, width, child.DesiredSize.Height));
            used += width;
        }
    }
}
