from django import forms

from .models import CategorySuggestion


class CategorySuggestionForm(forms.ModelForm):
    class Meta:
        model = CategorySuggestion
        fields = ['name', 'photo']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 120}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['photo'].widget.attrs.update({'class': 'form-control-file'})
